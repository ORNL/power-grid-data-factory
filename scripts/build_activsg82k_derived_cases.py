#!/usr/bin/env python3
"""Build the ACTIVSg82k derived cases that restore East-island feasibility.

Two derived MATPOWER files are written by textually patching the published
``case_SyntheticUSA.m`` (all non-branch sections, including ``mpc.dcline``, are
copied verbatim):

* ``activsg82k_rate_fix``: rateA of the East-island branches whose rating
  differs from ACTIVSg70k is restored to the ACTIVSg70k value (expected: 10).
* ``activsg82k_topo_fix``: East-island branches absent from ACTIVSg70k are
  dropped (expected: 4) and ACTIVSg70k branches absent from the 82k East island
  are appended verbatim (expected: 2).

The published source file is never modified. See
docs/activsg82k_base_case_infeasibility.md.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
from pathlib import Path

EAST_MAX_BUS = 70000
EXPECTED = {"rate_fix_rows": 10, "topo_removed": 4, "topo_added": 2}
SRC_82K = Path("external/tamu/activsg82k/extracted/case_SyntheticUSA.m")
SRC_70K = Path("external/tamu/activsg70k/extracted/case_ACTIVSg70k.m")
OUT = {
    "activsg82k_rate_fix": Path("external/tamu/activsg82k_rate_fix/extracted/case_SyntheticUSA_rate_fix.m"),
    "activsg82k_topo_fix": Path("external/tamu/activsg82k_topo_fix/extracted/case_SyntheticUSA_topo_fix.m"),
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def branch_section(lines: list[str]) -> tuple[int, int]:
    start = next(i for i, ln in enumerate(lines) if ln.startswith("mpc.branch = ["))
    end = next(i for i in range(start + 1, len(lines)) if lines[i].strip().startswith("];"))
    return start + 1, end  # [start, end) are data rows


def keyed_rows(lines: list[str], lo: int, hi: int, east_only: bool) -> dict[tuple, int]:
    seen: collections.Counter = collections.Counter()
    out: dict[tuple, int] = {}
    for i in range(lo, hi):
        f = lines[i].split()
        if not f or f[0].startswith("%"):
            continue
        a, b = int(f[0]), int(f[1])
        if east_only and (a > EAST_MAX_BUS or b > EAST_MAX_BUS):
            continue
        k = (a, b)
        out[k + (seen[k],)] = i
        seen[k] += 1
    return out


def rate_a(line: str) -> str:
    return line.split()[5]


def set_rate_a(line: str, value: str) -> str:
    lead = line[: len(line) - len(line.lstrip())]
    f = line.strip().split("\t")
    f[5] = value
    return lead + "\t".join(f) + ("\n" if line.endswith("\n") else "")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo-root", type=Path, default=Path("."))
    ap.add_argument("--force", action="store_true", help="overwrite existing derived files")
    args = ap.parse_args()
    root = args.repo_root.resolve()

    big = (root / SRC_82K).read_text().splitlines(keepends=True)
    std = (root / SRC_70K).read_text().splitlines(keepends=True)
    blo, bhi = branch_section(big)
    slo, shi = branch_section(std)
    kb = keyed_rows(big, blo, bhi, east_only=True)
    ks = keyed_rows(std, slo, shi, east_only=False)

    derated = sorted(k for k in kb.keys() & ks.keys() if float(rate_a(big[kb[k]])) != float(rate_a(std[ks[k]])))
    extra = sorted(kb.keys() - ks.keys())
    missing = sorted(ks.keys() - kb.keys())
    counts = {"rate_fix_rows": len(derated), "topo_removed": len(extra), "topo_added": len(missing)}
    if counts != EXPECTED:
        raise SystemExit(f"unexpected diff counts {counts}, expected {EXPECTED}")

    rate_lines = list(big)
    rate_changes = []
    for k in derated:
        old, new = rate_a(big[kb[k]]), rate_a(std[ks[k]])
        rate_lines[kb[k]] = set_rate_a(big[kb[k]], new)
        rate_changes.append({"fbus": k[0], "tbus": k[1], "occurrence": k[2], "rateA_82k": old, "rateA_70k": new})

    drop = {kb[k] for k in extra}
    added = [std[ks[k]] if std[ks[k]].endswith("\n") else std[ks[k]] + "\n" for k in missing]
    topo_lines = [ln for i, ln in enumerate(big[:bhi]) if i not in drop] + added + big[bhi:]
    assert len(topo_lines) == len(big) - len(extra) + len(missing)

    src_sha = sha256(root / SRC_82K)
    for case_id, lines, change in (
        ("activsg82k_rate_fix", rate_lines, {"rateA_restored": rate_changes}),
        ("activsg82k_topo_fix", topo_lines, {
            "branches_removed": [{"fbus": k[0], "tbus": k[1], "occurrence": k[2]} for k in extra],
            "branches_added_from_activsg70k": [ln.strip() for ln in added],
        }),
    ):
        out = root / OUT[case_id]
        if out.exists() and not args.force:
            raise SystemExit(f"{out} exists; pass --force to overwrite")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("".join(lines))
        manifest = {
            "case_id": case_id,
            "derived_from": {"case_id": "activsg82k", "path": str(SRC_82K), "sha256": src_sha},
            "reference": {"case_id": "activsg70k", "path": str(SRC_70K), "sha256": sha256(root / SRC_70K)},
            "east_island_max_bus": EAST_MAX_BUS,
            "output": {"path": str(OUT[case_id]), "sha256": sha256(out)},
            "changes": change,
            "generator": "scripts/build_activsg82k_derived_cases.py",
        }
        (out.parent.parent / "derived_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        print(f"{case_id}: {out} sha256={manifest['output']['sha256']}")
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
