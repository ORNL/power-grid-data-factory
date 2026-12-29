#!/usr/bin/env python3
"""Validate completion of the Stefano legacy repair and emit its publication manifest."""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-root", required=True)
    parser.add_argument("--output", required=True)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    work = Path(args.work_root).resolve()
    extraction = json.loads((work / "extraction_manifest.json").read_text(encoding="utf-8"))
    selected = int(extraction["counts"]["selected"])
    linear_path = work / "linear_cost_manifest.json"
    linear = json.loads(linear_path.read_text(encoding="utf-8")) if linear_path.is_file() else {}
    seen: set[str] = set()
    statuses: Counter[str] = Counter()
    malformed = 0
    files = 0
    for samples in sorted((work / "runs").glob("shard_*/ac_opf/samples.jsonl")):
        files += 1
        with samples.open(encoding="utf-8") as handle:
            for line in handle:
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    malformed += 1
                    continue
                candidate_id = str(record.get("candidate_id", ""))
                if candidate_id:
                    seen.add(candidate_id)
                statuses[str(record.get("termination_status", "unknown"))] += 1
    result = {
        "complete": len(seen) >= selected and malformed == 0,
        "selected_candidates": selected,
        "unique_repaired_candidate_ids": len(seen),
        "missing_candidate_ids": max(0, selected - len(seen)),
        "repair_sample_files": files,
        "repair_status_counts": dict(statuses),
        "repair_successes": sum(value for status, value in statuses.items() if status in {
            "LOCALLY_SOLVED", "ALMOST_LOCALLY_SOLVED", "OPTIMAL",
        }),
        "linear_cost_counts": linear.get("counts", {}),
        "publication_policy": {
            "corrected_quadratic_and_retries": str((work / "runs").resolve()),
            "corrected_linear_objectives": str((work / "linear_corrected_objectives.jsonl").resolve()),
            "original_archive": "retain as legacy source only; never merge into corrected outputs without provenance",
            "split": "parent network/topology must be assigned atomically at packaging time",
        },
    }
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    if not result["complete"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
