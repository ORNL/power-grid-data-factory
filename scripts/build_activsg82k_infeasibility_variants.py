#!/usr/bin/env python3
"""Build the case JSONs used to diagnose the activsg82k base-case infeasibility.

See docs/activsg82k_base_case_infeasibility.md. Each output is solved with
`julia/debug_basecase.jl pipeline_dc <case_json> <out_prefix>`.
"""
from __future__ import annotations

import argparse
import collections
import copy
import json
from pathlib import Path

from grid_data_factory.parsers.matpower import parse_matpower_case
from grid_data_factory.sources.registry import resolve_case_file

ISLANDS = {
    "east70k": (1, 70000),
    "west10k": (2010001, 2080100),
    "texas2k": (3001001, 3008160),
}


def island(case: dict, lo: int, hi: int, name: str) -> dict:
    inb = lambda bus: lo <= int(bus) <= hi
    return dict(
        case,
        case_id=f"activsg82k_{name}",
        buses=[b for b in case["buses"] if inb(b["bus_id"])],
        loads=[l for l in case["loads"] if inb(l["bus_id"])],
        generators=[g for g in case["generators"] if inb(g["bus_id"])],
        branches=[r for r in case["branches"] if inb(r["from"])],
    )


def branch_index(branches: list[dict]) -> dict[tuple, int]:
    seen: collections.Counter = collections.Counter()
    out = {}
    for i, r in enumerate(branches):
        k = (r["from"], r["to"])
        out[k + (seen[k],)] = i
        seen[k] += 1
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo-root", type=Path, default=Path("."))
    ap.add_argument("--out-dir", type=Path, default=Path("data/scratch/debug_82k_basecase"))
    args = ap.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)

    big = parse_matpower_case(resolve_case_file(args.repo_root, "activsg82k"), "activsg82k")
    std = parse_matpower_case(resolve_case_file(args.repo_root, "activsg70k"), "activsg70k")
    outputs = {"activsg82k": big, "activsg70k": std}
    for name, (lo, hi) in ISLANDS.items():
        outputs[f"island_{name}"] = island(big, lo, hi, name)
    east = outputs["island_east70k"]

    ke, ks = branch_index(east["branches"]), branch_index(std["branches"])
    derated = [k for k in ke.keys() & ks.keys()
               if east["branches"][ke[k]]["rate_a"] != std["branches"][ks[k]]["rate_a"]]
    print("rate_a differs from activsg70k:")
    for k in sorted(derated):
        print(f"  {k}: {std['branches'][ks[k]]['rate_a']} -> {east['branches'][ke[k]]['rate_a']}")
    print("branches only in activsg82k:", sorted(ke.keys() - ks.keys()))
    print("branches only in activsg70k:", sorted(ks.keys() - ke.keys()))

    def revert_rates(c):
        for k in derated:
            c["branches"][ke[k]]["rate_a"] = std["branches"][ks[k]]["rate_a"]

    def revert_topology(c):
        c["branches"] = ([c["branches"][i] for k, i in ke.items() if k in ks]
                         + [std["branches"][ks[k]] for k in sorted(ks.keys() - ke.keys())])

    def revert_shunts(c):
        by_bus = {b["bus_id"]: b for b in std["buses"]}
        for b in c["buses"]:
            b["gs"], b["bs"] = by_bus[b["bus_id"]]["gs"], by_bus[b["bus_id"]]["bs"]

    def revert_generators(c):
        c["generators"] = copy.deepcopy(std["generators"])

    def unlimited(c):
        for r in c["branches"]:
            r["rate_a"] = r["rate_b"] = r["rate_c"] = 1.0e6

    def add_30304_30310(c):
        c["branches"].append(next(r for r in std["branches"] if (r["from"], r["to"]) == ("30304", "30310")))

    variants = {
        "rates": [revert_rates],
        "topo": [revert_topology],
        "rates_topo": [revert_rates, revert_topology],
        "unlimited": [unlimited],
        "shunt": [revert_shunts],
        "gens": [revert_generators],
        "add30304": [add_30304_30310],
    }
    for name, edits in variants.items():
        c = copy.deepcopy(east)
        for edit in edits:
            edit(c)
        outputs[f"east_fix_{name}"] = c

    for name, case in outputs.items():
        path = args.out_dir / f"{name}_case.json"
        path.write_text(json.dumps(case))
        print("wrote", path)


if __name__ == "__main__":
    main()
