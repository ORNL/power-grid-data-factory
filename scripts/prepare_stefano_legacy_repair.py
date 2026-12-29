#!/usr/bin/env python3
"""Extract legacy AC-OPF rows that need corrected-cost re-solve from tar.zst archives."""
from __future__ import annotations

import argparse
import json
import subprocess
from collections import Counter
from pathlib import Path
from typing import BinaryIO

RETRY_STATUSES = {"ITERATION_LIMIT", "timeout", "process_error", "MEMORY_LIMIT", "exception", "server_exception"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", action="append", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--include-linear-retries", action="store_true", help="Retry iteration/timeout/process failures on linear-only cases too.")
    parser.add_argument("--include-invalid-model", action="store_true", help="Also re-solve INVALID_MODEL rows.")
    parser.add_argument("--all-except", type=Path, help="Select every row whose candidate ID is not in this candidates JSONL.")
    return parser.parse_args()


def _stream(archive: Path) -> BinaryIO:
    process = subprocess.Popen(
        ["tar", "--zstd", "-xOf", str(archive), "--wildcards", "*/ac_opf/samples.jsonl"],
        stdout=subprocess.PIPE,
    )
    assert process.stdout is not None
    return process.stdout


def _has_quadratic_cost(record: dict) -> bool:
    generators = ((record.get("inputs") or {}).get("resolved_case") or {}).get("generators") or []
    return any(float((generator.get("cost") or [0.0])[0]) != 0.0 for generator in generators)


def main() -> None:
    args = parse_args()
    output = Path(args.output)
    manifest_path = Path(args.manifest)
    output.parent.mkdir(parents=True, exist_ok=True)
    counts = Counter()
    by_case: dict[str, Counter[str]] = {}
    seen: set[str] = set()
    if args.all_except:
        with args.all_except.open(encoding="utf-8") as handle:
            seen = {json.loads(line)["candidate_id"] for line in handle}
        counts["already_selected_elsewhere"] = len(seen)
    for raw_archive in args.archive:
        archive = Path(raw_archive).resolve()
        counts["archives"] += 1
        process = subprocess.Popen(
            ["tar", "--zstd", "-xOf", str(archive), "--wildcards", "*/ac_opf/samples.jsonl"],
            stdout=subprocess.PIPE,
        )
        assert process.stdout is not None
        linear_only_archive = "ieee_cases_14_57_118" in archive.name or "ieee_cases_14_57_118" in str(archive.parent)
        with output.open("ab" if counts["archives"] > 1 else "wb") as destination:
            for raw_line in process.stdout:
                retry_marker = any(f'"termination_status": "{status}"'.encode() in raw_line for status in RETRY_STATUSES)
                if linear_only_archive and not retry_marker and not args.all_except:
                    continue
                try:
                    record = json.loads(raw_line)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    counts["malformed"] += 1
                    continue
                case_id = str(record.get("case_id", ""))
                status = str(record.get("termination_status", ""))
                success = bool(record.get("success", False))
                quadratic = False if linear_only_archive else _has_quadratic_cost(record)
                retry_failure = status in RETRY_STATUSES and (quadratic or args.include_linear_retries)
                reason = "quadratic_cost" if success and quadratic else "solver_failure" if retry_failure else ""
                if args.include_invalid_model and status == "INVALID_MODEL":
                    reason = "invalid_model"
                if args.all_except:
                    reason = "full_network_model"
                    counts["rows"] += 1
                    candidate_id = str(record.get("candidate_id", ""))
                    if candidate_id in seen:
                        counts["rows_already_selected"] += 1
                        continue
                    seen.add(candidate_id)
                if not reason:
                    continue
                candidate = dict((record.get("inputs") or {}).get("candidate") or {})
                if not candidate:
                    counts["missing_candidate"] += 1
                    continue
                candidate["_legacy_repair_reason"] = reason
                candidate["_legacy_source_archive"] = str(archive)
                candidate["_legacy_original_status"] = status
                candidate["_legacy_original_candidate_id"] = record.get("candidate_id")
                candidate["_legacy_original_run_id"] = record.get("run_id")
                candidate["_legacy_cost_convention"] = "pre_2026_10_23"
                destination.write(json.dumps(candidate, separators=(",", ":")).encode() + b"\n")
                counts["selected"] += 1
                counts[reason] += 1
                by_case.setdefault(case_id, Counter())[reason] += 1
        return_code = process.wait()
        if return_code != 0:
            raise SystemExit(f"archive stream failed: {archive} (exit {return_code})")
    result = {
        "archives": [str(Path(path).resolve()) for path in args.archive],
        "output": str(output.resolve()),
        "include_linear_retries": args.include_linear_retries,
        "counts": dict(counts),
        "by_case": {key: dict(value) for key, value in sorted(by_case.items())},
        "excluded_policy": f"candidates listed in {args.all_except.resolve()}" if args.all_except
        else "LOCALLY_INFEASIBLE, " + ("" if args.include_invalid_model else "INVALID_MODEL, ")
        + "and linear-only converged rows are not re-solved",
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
