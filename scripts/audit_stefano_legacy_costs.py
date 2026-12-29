#!/usr/bin/env python3
"""Audit/restate legacy linear-only PowerModels objectives from archived samples."""
from __future__ import annotations

import argparse
import json
import subprocess
from collections import Counter
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", action="append", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--manifest", required=True)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    counts: Counter[str] = Counter()
    with output.open("w", encoding="utf-8") as dst:
        for archive in args.archive:
            command = ["tar", "--zstd", "-xOf", str(Path(archive).resolve()), "--wildcards", "*/ac_opf/samples.jsonl"]
            with subprocess.Popen(command, stdout=subprocess.PIPE) as process:
                assert process.stdout is not None
                for raw_line in process.stdout:
                    try:
                        record = json.loads(raw_line)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        counts["malformed"] += 1
                        continue
                    if not record.get("success"):
                        continue
                    case = ((record.get("inputs") or {}).get("resolved_case") or {})
                    generators = case.get("generators") or []
                    quadratic = any(float((gen.get("cost") or [0.0])[0]) != 0.0 for gen in generators)
                    if quadratic:
                        counts["quadratic_converged_needs_resolve"] += 1
                        continue
                    result = record.get("result") or {}
                    objective = result.get("objective", record.get("objective"))
                    base_mva = float(case.get("base_mva", 100.0))
                    if objective is None:
                        counts["missing_objective"] += 1
                        continue
                    corrected = {
                        "candidate_id": record.get("candidate_id"),
                        "run_id": record.get("run_id"),
                        "case_id": record.get("case_id"),
                        "legacy_objective": objective,
                        "corrected_objective": float(objective) * base_mva,
                        "base_mva_multiplier": base_mva,
                        "cost_convention": "per_unit_scaled_v2",
                        "correction_method": "linear_only_common_factor",
                    }
                    dst.write(json.dumps(corrected, separators=(",", ":")) + "\n")
                    counts["linear_converged_corrected"] += 1
            if process.returncode != 0:
                raise SystemExit(f"archive stream failed: {archive}")
    manifest = {
        "archives": [str(Path(path).resolve()) for path in args.archive],
        "corrected_objectives": str(output.resolve()),
        "counts": dict(counts),
        "caveat": "Only linear-only converged objectives are multiplied by baseMVA; quadratic rows require re-solve.",
    }
    Path(args.manifest).parent.mkdir(parents=True, exist_ok=True)
    Path(args.manifest).write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
