#!/usr/bin/env python3
"""Publish corrected Stefano AC-OPF archives with an atomic, backup-preserving swap."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any

from backfill_cost_scaling import rescale_linear

LEGACY_ROOT = Path("/lustre/orion/lrn116/proj-shared/mlupopa/StefanoKibaek_dataset/AC-OPF/Power Models - Julia Solver")
DEFAULT_WORK = Path("data/outputs/repairs/stefano_legacy_v1")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-root", type=Path, default=DEFAULT_WORK)
    parser.add_argument("--full-work-root", type=Path, help="Re-solves of all remaining rows; every legacy row must then be replaced.")
    parser.add_argument("--legacy-root", type=Path, default=LEGACY_ROOT)
    parser.add_argument("--zstd-level", type=int, default=6)
    parser.add_argument("--resume", action="store_true", help="Continue an existing corrected_stage tree.")
    parser.add_argument("--workers", type=int, default=min(32, os.cpu_count() or 1), help="Parallel archive-shard rewrites.")
    return parser.parse_args()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(16 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _index_repairs(works: list[Path], database: Path, expected: int, resume: bool) -> int:
    marker = database.with_name(f"{database.stem}.complete.json")
    if resume and database.exists() and marker.exists():
        indexed = int(json.loads(marker.read_text(encoding="utf-8"))["indexed_rows"])
        if indexed != expected:
            raise RuntimeError(f"resume repair index has {indexed} rows, expected {expected}")
        return indexed
    if database.exists():
        database.unlink()
    connection = sqlite3.connect(database)
    connection.execute("create table repairs (candidate_id text primary key, path text not null, offset integer not null, length integer not null)")
    indexed = 0
    for samples in sorted(path for work in works for path in (work / "runs").glob("shard_*/ac_opf/samples.jsonl")):
        offset = 0
        with samples.open("rb") as handle:
            for raw in handle:
                length = len(raw)
                record = json.loads(raw)
                candidate_id = str(record.get("candidate_id", ""))
                if candidate_id:
                    # A failed attempt never displaces a successful one.
                    verb = "replace" if record.get("success") else "ignore"
                    connection.execute(f"insert or {verb} into repairs values (?, ?, ?, ?)",
                                       (candidate_id, str(samples.resolve()), offset, length))
                    indexed += 1
                offset += length
    connection.commit()
    connection.close()
    marker.write_text(json.dumps({"indexed_rows": indexed}) + "\n", encoding="utf-8")
    return indexed


def _load_linear_corrections(work: Path) -> dict[str, float]:
    path = work / "linear_corrected_objectives.jsonl"
    values: dict[str, float] = {}
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            values[str(row["candidate_id"])] = float(row["corrected_objective"])
    return values


def _correct_record(record: dict[str, Any], linear: dict[str, float]) -> bool:
    candidate_id = str(record.get("candidate_id", ""))
    corrected = linear.get(candidate_id)
    if corrected is None:
        return False
    # Rescales objective, raw objective, pg_cost and any stored duals together.
    status = rescale_linear(record, datetime.now(timezone.utc).isoformat())
    if status != "exact_linear" or abs(record["objective"] - corrected) > 1e-6 * max(1.0, abs(corrected)):
        raise RuntimeError(f"linear correction not reproduced for {candidate_id}: {status}")
    provenance = record.setdefault("repair_provenance", {})
    provenance.update({
        "reason": "linear_only_objective_base_mva_rescale",
        "previous_objective_legacy": True,
        "source": "StefanoKibaek legacy archive",
    })
    return True


def _replace_one_archive_file(samples: Path, repairs_db: Path, linear: dict[str, float]) -> Counter[str]:
    counts: Counter[str] = Counter()
    done = samples.with_suffix(".jsonl.publish_complete")
    if done.exists():
        counts["previously_replaced_shards"] += 1
        return counts

    candidate_ids: list[str] = []
    with samples.open("rb") as source:
        for raw in source:
            try:
                candidate_ids.append(str(json.loads(raw).get("candidate_id", "")))
            except json.JSONDecodeError:
                candidate_ids.append("")

    grouped: dict[str, list[tuple[int, int, str]]] = {}
    unique_ids = list(dict.fromkeys(candidate_id for candidate_id in candidate_ids if candidate_id))
    connection = sqlite3.connect(f"file:{repairs_db.resolve()}?mode=ro", uri=True)
    for start in range(0, len(unique_ids), 500):
        batch = unique_ids[start:start + 500]
        placeholders = ",".join("?" for _ in batch)
        rows = connection.execute(
            f"select candidate_id, path, offset, length from repairs where candidate_id in ({placeholders})",
            batch,
        )
        for candidate_id, path, offset, length in rows:
            grouped.setdefault(path, []).append((int(offset), int(length), candidate_id))
    connection.close()

    replacements: dict[str, bytes] = {}
    for path, entries in grouped.items():
        with Path(path).open("rb") as repaired_file:
            for offset, length, candidate_id in sorted(entries):
                repaired_file.seek(offset)
                replacements[candidate_id] = repaired_file.read(length)

    temporary = samples.with_suffix(".jsonl.publish_in_progress")
    temporary.unlink(missing_ok=True)
    with samples.open("rb") as source, temporary.open("wb") as destination:
        for raw, candidate_id in zip(source, candidate_ids):
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                counts["malformed_preserved"] += 1
                destination.write(raw)
                continue
            replacement = replacements.get(candidate_id)
            if replacement is not None:
                repaired = json.loads(replacement)
                repaired["legacy_repair_candidate_id"] = candidate_id
                destination.write(json.dumps(repaired, separators=(",", ":")).encode() + b"\n")
                counts["repaired_replaced"] += 1
                if record.get("success") and not repaired.get("success"):
                    counts["converged_legacy_resolve_failed"] += 1
                continue
            if _correct_record(record, linear):
                destination.write(json.dumps(record, separators=(",", ":")).encode() + b"\n")
                counts["linear_corrected"] += 1
                continue
            destination.write(raw)
            counts["unchanged"] += 1
    os.replace(temporary, samples)
    done.touch()
    return counts


def _replace_archive_records(
    source_samples_root: Path, repairs_db: Path, linear: dict[str, float], workers: int
) -> Counter[str]:
    samples = sorted(source_samples_root.glob("**/ac_opf/samples.jsonl"))
    counts: Counter[str] = Counter()
    worker = partial(_replace_one_archive_file, repairs_db=repairs_db, linear=linear)
    with ProcessPoolExecutor(max_workers=max(1, workers)) as pool:
        for shard_counts in pool.map(worker, samples):
            counts.update(shard_counts)
    return counts


def _summarize(root: Path) -> dict[str, Any]:
    statuses: Counter[str] = Counter()
    malformed = 0
    total = 0
    for samples in root.glob("**/ac_opf/samples.jsonl"):
        with samples.open("rb") as handle:
            for raw in handle:
                try:
                    record = json.loads(raw)
                except json.JSONDecodeError:
                    malformed += 1
                    continue
                total += 1
                statuses[str(record.get("termination_status", "unknown"))] += 1
    return {"total_records": total, "status_histogram": dict(statuses), "malformed_rows": malformed}


def main() -> None:
    args = parse_args()
    work = args.work_root.resolve()
    legacy = args.legacy_root.resolve()
    works = [work]
    if args.full_work_root:
        works.append(args.full_work_root.resolve())
    for root in works:
        validation = json.loads((root / "publication_manifest.json").read_text(encoding="utf-8"))
        if validation.get("complete") is not True:
            raise SystemExit(f"{root}/publication_manifest.json is not complete")
    stage_parent = legacy.parent / f"{legacy.name}.corrected_stage"
    backup = legacy.parent / f"{legacy.name}.legacy_backup_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
    if stage_parent.exists() and not args.resume:
        raise SystemExit(f"staging path already exists: {stage_parent}")
    stage_parent.mkdir(parents=True, exist_ok=True)
    repair_db = work / "publication_repairs.sqlite"
    expected = sum(int(json.loads((root / "publication_manifest.json").read_text(encoding="utf-8"))["unique_repaired_candidate_ids"]) for root in works)
    indexed = _index_repairs(works, repair_db, expected, args.resume)
    linear = {} if args.full_work_root else _load_linear_corrections(work)
    archive_summaries = []
    source_root = legacy / "no_admittance_perturbations_no_grid_upgrades"
    stage_variant = stage_parent / "no_admittance_perturbations_no_grid_upgrades"
    stage_variant.mkdir(parents=True, exist_ok=True)
    for original in sorted(source_root.glob("*/round_000_raw.tar.zst")):
        group = original.parent.name
        destination_group = stage_variant / group
        destination_group.mkdir(parents=True, exist_ok=True)
        complete_marker = destination_group / ".archive_complete.json"
        extraction_marker = destination_group / ".extraction_complete"
        if complete_marker.exists():
            archive_summaries.append(json.loads(complete_marker.read_text(encoding="utf-8")))
            continue
        if not extraction_marker.exists():
            if args.resume:
                # The interrupted tar process may have left one active file truncated.
                newest = sorted((path for path in destination_group.glob("data/**/*") if path.is_file()),
                                key=lambda path: path.stat().st_mtime, reverse=True)[:16]
                for path in newest:
                    path.unlink(missing_ok=True)
                extract = ["tar", "--zstd", "--skip-old-files", "-xf", str(original), "-C", str(destination_group)]
            else:
                extract = ["tar", "--zstd", "-xf", str(original), "-C", str(destination_group)]
            subprocess.run(extract, check=True)
            extraction_marker.touch()
        archive_data_root = destination_group / "data" / "outputs" / "runs" / "mapreduce_round_000"
        if not archive_data_root.exists():
            raise RuntimeError(f"expected round root missing after extraction: {archive_data_root}")
        replacements = _replace_archive_records(archive_data_root, repair_db, linear, args.workers)
        if args.full_work_root and replacements["unchanged"]:
            raise RuntimeError(f"{group}: {replacements['unchanged']} rows were not re-solved on the full network")
        summary = _summarize(archive_data_root)
        summary.update({"group": group, "replacement_counts": dict(replacements)})
        output_archive = destination_group / "round_000_raw.tar.zst"
        original_index = original.parent / "round_000_shard_campaign_dirs.txt"
        if original_index.exists():
            shutil.copy2(original_index, destination_group / original_index.name)
        subprocess.run(["tar", "--zstd", "-cf", str(output_archive), "-C", str(archive_data_root.parents[3]), "data"], check=True)
        (output_archive.with_suffix(output_archive.suffix + ".sha256")).write_text(f"{sha256(output_archive)}  {output_archive.name}\n", encoding="utf-8")
        (destination_group / "round_000_convergence_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        extracted_data = destination_group / "data"
        if extracted_data.exists():
            shutil.rmtree(extracted_data)
        archive_summaries.append(summary)
        complete_marker.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    manifest = {
        "schema_version": 1,
        "published_at": datetime.now(timezone.utc).isoformat(),
        "cost_convention": "per_unit_scaled_v2",
        "network_model": "full (taps, shunts, line charging)" if args.full_work_root else "mixed",
        "indexed_repair_rows": indexed,
        "linear_corrected_candidate_ids": len(linear),
        "repair_publication_manifests": [str(root / "publication_manifest.json") for root in works],
        "archives": archive_summaries,
        "original_archive_backup": str(backup),
        "excluded_stale_artifacts": [
            "round_000_campaign_meta.tar.zst",
            "round_000_campaign_meta.tar.zst.sha256",
            "round_000_campaign_meta_files.txt",
        ],
        "publication_note": "Old metadata ledgers described pre-fix objectives and are retained only in the backup.",
    }
    (stage_parent / "publication_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    repair_db.unlink(missing_ok=True)
    os.rename(legacy, backup)
    try:
        os.rename(stage_parent, legacy)
    except BaseException:
        os.rename(backup, legacy)
        raise
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
