# ACTIVSg82k (SyntheticUSA) Base-Case Infeasibility

**Status:** root cause identified (2026-11-22); the case is unmodified and no fix
has been applied yet.
**Applies to:** case id `activsg82k`, source file
`external/tamu/activsg82k/extracted/case_SyntheticUSA.m` (TAMU, May 31, 2018).

## Summary

The published TAMU ACTIVSg82k case cannot be solved at its own nominal load
(`global_load_scale = 1.0`), under DC OPF or AC OPF. The cause is a small edit
TAMU made to the eastern interconnection when assembling the case. In about ten
transmission lines around buses 30316–30933, TAMU lowered the thermal ratings by
roughly 25–40% compared with the standalone `case_ACTIVSg70k.m`. In the same
area, they also replaced one branch with two others. Together these changes
leave that area without enough transfer capacity for its nominal power flows.

This is a property of the source data, not of our pipeline. The raw MATPOWER
file parsed by PowerModels fails in the same way as our converted case JSON.

**Consequence for datasets:** every activsg82k AC-OPF sample at or near load
scale 1.0 is expected to end infeasible or at the iteration limit. A low
activsg82k convergence rate is therefore not a solver or HPC problem. Do not
spend compute trying to "fix" it with solver options (linear solver,
`max_iter`, warm start, `mu_init`), because none of these can make an
infeasible problem feasible.

## Symptom that triggered the investigation

In the `activsg_hsl_full_3b` campaign (`data/outputs/runs_3b_activsg_hsl_full`,
1,024 shards, PowerModels + Ipopt with ma27 and a ma57 retry), activsg82k
converged far less often than activsg70k:

| Case | Solved | Almost solved | Iteration limit | Infeasible | Timeout | Converged |
|---|---|---|---|---|---|---|
| activsg70k | 6,490 | 3,975 | 10,787 | 5,088 | 2,387 | 36.3% |
| activsg82k | 102 | 60 | 2,882 | 2,760 | 20 | 2.8% (162/5,834) |

The features of 1,390 activsg82k records were analysed. Convergence depended
almost entirely on the load scale:

| `global_load_scale` | Converged |
|---|---|
| 0.70–0.75 | 52% |
| 0.75–0.80 | 18% |
| ≥ 0.80 | 0% |

- Between 0.80 and 0.90, failures were mostly iteration limits; infeasible
  results take over from 0.90 upward.
- Only the `low_load` regime ever converged (16%); the other 12 regimes
  converged 0% of the time.
- A run that failed with ma27 failed the same way when retried with ma57.

## Structure of the case

`case_SyntheticUSA.m` is a composite. Its header states that it was "created by
combining case_ACTIVSg70k (eastern US), case_ACTIVSg10k (western US) and
case_ACTIVSg2k (Texas), connecting the 3 interconnections with nine DC lines."

| Interconnection | Bus id range | Buses | Gens (in service) | Branches | Load (MW) | Pmax (MW) | P headroom | Source case |
|---|---|---|---|---|---|---|---|---|
| East | 1–70000 | 70,000 | 8,106 | 88,209 | 594,659 | 696,774 | 17.2% | ACTIVSg70k, **with edits** |
| West | 2010001–2080100 | 10,000 | 1,937 | 12,706 | 150,917 | 170,021 | 12.7% | ACTIVSg10k, renumbered |
| Texas | 3001001–3008160 | 2,000 | 432 | 3,206 | 67,109 | 81,202 | 21.0% | ACTIVSg2000, renumbered |

- **No AC links between interconnections:** the three grids are joined only by
  nine fixed-flow DC lines in the `mpc.dcline` section (one 500 MW and eight
  100 MW, 1,300 MW in total). Each line's `Pmin` equals its `Pmax`, so the flow
  is fixed.
- **Not just a relabelled copy:** the East block keeps the original 70k bus
  numbers, but its contents differ from `case_ACTIVSg70k.m`:
  - 64 bus shunt values changed;
  - 10 branch ratings lowered;
  - 4 branches added and 2 removed;
  - one 84 MW generator removed;
  - generator voltage setpoints differ slightly.
- **West and Texas:** these blocks match their standalone cases in totals
  (buses, branches, generators, load and Pmax), but they were renumbered. They
  were not compared field by field.

## Diagnosis

All solves used PowerModels with Ipopt and HSL ma57 (`tol = 1e-8`,
`max_iter = 3000`), at load scale 1.0 with no perturbation.

### Step 1: whole case and individual source cases (Slurm job 218542)

| Model | DC OPF | AC PF (NLsolve) | AC OPF |
|---|---|---|---|
| ACTIVSg2000 (raw `.m`) | solved | converged | solved (9 s) |
| ACTIVSg10k (raw `.m`) | solved | did not converge | solved (61 s) |
| ACTIVSg70k (raw `.m`) | solved | did not converge | solved (410 s, obj 1.64395e7) |
| ACTIVSg70k (pipeline JSON) | — | — | solved (423 s, same objective) |
| **ACTIVSg82k (raw `.m`, DC lines included)** | **locally infeasible** (constraint violation 0.786) | not supported with dclines | **locally infeasible** |
| **ACTIVSg82k (pipeline JSON, no DC lines)** | — | — | **locally infeasible** |

This rules out several explanations:

- **Pipeline conversion:** ruled out. The pipeline JSON and the raw `.m` file
  give identical results for 70k, and both fail for 82k.
- **Problem size:** ruled out. Every source case solves on its own.
- **Missing DC lines:** ruled out. 82k is infeasible with and without them.

### Step 2: each interconnection separately (pipeline JSON)

| Interconnection | DC OPF | AC OPF |
|---|---|---|
| Texas (2k block) | solved | solved |
| West (10k block) | solved | solved |
| **East (70k block)** | **locally infeasible** (constraint violation 0.803) | — |

The infeasibility is entirely in the East block, which solves when taken from
the standalone 70k case.

### Step 3: undo one group of East-block edits at a time (DC OPF)

| East block with … reverted to the ACTIVSg70k values | DC OPF result |
|---|---|
| nothing (as published) | infeasible |
| bus shunts (`gs`, `bs`) | infeasible |
| generators (including the removed 84 MW unit) | infeasible |
| only the removed branch 30304–30310 restored | infeasible |
| **branch ratings of the 10 lowered branches** | **solved** (obj 1.55156e7) |
| **topology: drop the 4 added branches, restore the 2 removed** | **solved** (obj 1.55472e7) |
| ratings and topology | solved (obj 1.55063e7) |
| all thermal limits removed (`rate_a = 1e6`) | solved (obj 1.55063e7) |

Removing every thermal limit gives the same objective as reverting both
ratings and topology. So thermal ratings are the only binding problem, and
they bind only in this one area.

## Root cause: the edited area near buses 30316–30933

**Branches whose `rate_a` is lower in ACTIVSg82k than in ACTIVSg70k (MVA):**

| From | To | ACTIVSg70k | ACTIVSg82k | Change |
|---|---|---|---|---|
| 30316 | 30319 | 190.0 | 135.32 | −29% |
| 30319 | 30447 | 170.0 | 130.76 | −23% |
| 30343 | 30338 | 160.0 | 110.68 | −31% |
| 30436 | 30449 | 170.0 | 109.02 | −36% |
| 30448 | 30840 | 240.0 | 139.60 | −42% |
| 30449 | 30448 | 170.0 | 134.25 | −21% |
| 30451 | 30436 | 160.0 | 118.68 | −26% |
| 30840 | 30323 | 160.0 | 128.78 | −20% |
| 30933 | 30840 (circuit 1) | 200.0 | 143.67 | −28% |
| 30933 | 30840 (circuit 2) | 200.0 | 143.67 | −28% |

**Topology differences in the East block:**

| | Branch | r | x | rate_a |
|---|---|---|---|---|
| removed | 30839 → 30322 | 0.016 | 0.045 | 600 |
| removed | 30304 → 30310 | 0.016 | 0.034 | 400 |
| added | 30322 → 30839 (×2) | 0.004 | 0.034 | 400 each |
| added | 54736 → 56767 | 0.001543 | 0.025158 | 2564.91 |
| added | 6991 → 13525 | 0.027783 | 0.150504 | 215.57 |

The two parallel 30322–30839 branches have lower impedance than the 600 MVA
branch they replace, so they pull more flow into the area where the ratings
were lowered. Undoing either change alone, the ratings or the 30322/30839
rerouting, makes the base case feasible.

This also explains the campaign pattern: the operating point only fits within
the lowered ratings when load is cut to below about 0.8 of nominal.

## Related finding: DC lines are dropped by the pipeline

`parse_matpower_case` (`src/grid_data_factory/parsers/matpower.py`) reads only
the `bus`, `gen`, `branch` and `gencost` sections, and `to_powermodels_data`
(`julia/run_opf.jl`) always sets `dcline` to empty. Every activsg82k sample
generated so far was therefore solved as three independent AC grids, without
the 1,300 MW of DC transfers. This is not the cause of the infeasibility (see
Step 1), but it does mean activsg82k samples do not represent the published
interconnected model. The same limitation applies to any other MATPOWER case
with an `mpc.dcline` section.

## Open items and options

Options 1–3 are each set up as a separate sub-campaign (see "Sub-campaigns"
below). Option 4 has not been implemented.

1. **Restore the ACTIVSg70k ratings on the 10 branches above.** This is the
   smallest change that makes the case feasible (DC OPF verified; AC OPF still
   to be confirmed). It would have to be registered as a documented derived
   case (e.g. `activsg82k_rate_fix`), never written over the preserved source.
2. **Restore the ACTIVSg70k topology near 30322/30839** instead.
3. **Keep the case as published and sample only load scale ≤ 0.75**, accepting
   that its operating range is narrower than for other cases.
4. Independently of the above, **add `dcline` support** to the parser and the
   Julia conversion.

Whichever option is chosen, existing activsg82k records must stay labelled as
generated from the unmodified case, with DC lines dropped.

## Sub-campaigns

| Variant | Case id | Campaign id | What changes |
|---|---|---|---|
| `rate_fix` | `activsg82k_rate_fix` | `activsg82k_rate_fix_3b` | rateA of the 10 branches above set to the ACTIVSg70k value |
| `topo_fix` | `activsg82k_topo_fix` | `activsg82k_topo_fix_3b` | 30322→30839 ×2, 54736→56767 and 6991→13525 removed; ACTIVSg70k rows 30839→30322 and 30304→30310 appended |
| `load_cap075` | `activsg82k` (published) | `activsg82k_load_cap075_3b` | `global_load_scale` capped at 0.75 |

- **Derived cases.** `scripts/build_activsg82k_derived_cases.py` writes
  `external/tamu/activsg82k_{rate_fix,topo_fix}/extracted/*.m`. It patches
  only the branch rows of `case_SyntheticUSA.m` and copies every other section
  verbatim. It also writes `derived_manifest.json` with the source and output
  sha256 and the list of changes. Both cases are registered in
  `configs/sources.yaml` under `tamu` with `acquisition_mode: derived`,
  `source_origin: derived` and `derived_sha256`. The published file is never
  modified.
- **Load cap.** `create_operating_point.py --max-global-load-scale`
  (forwarded by `bootstrap_adaptive_campaign.py` and by the
  `MAX_GLOBAL_LOAD_SCALE` variable of `riker_3b_round.sbatch`) scales any
  regime range `[lo, hi]` with `hi > cap` to `[lo·cap/hi, cap]`. All 14
  regimes are kept, and `global_load_scale` ends up in about 0.57–0.75.
  Capped candidates record `max_global_load_scale`. Reference load-snapshot
  candidates (load 1.0) are not emitted when the cap is below 1.0.
- **Supervisor.** `configs/slurm/riker_activsg82k_subcampaign_supervisor.sbatch`,
  with `VARIANT=rate_fix|topo_fix|load_cap075`. The first cycle bootstraps
  inside the runner job; later cycles resume. The supervisor self-chains with
  `afterany` and stops once the reduce report is ok. Default sizing:
  `BUDGET=216698`, `PER_CASE=217886`, `SHARD_COUNT=8192`; override these at
  submission.
- **Pre-launch check.** `configs/slurm/riker_activsg82k_subcampaign_validate.sbatch`
  runs DC OPF, AC PF and AC OPF on the raw base case of each variant: both
  derived cases at load 1.0, and the published case at load 0.75 and 0.70.
- DC lines are still dropped by the pipeline in all three sub-campaigns
  (item 4).

## How to reproduce

```bash
cd $ROOT   # repository root
unset PYTHONUSERBASE PYTHONNOUSERSITE
PYTHONPATH=src .venv-riker/bin/python scripts/build_activsg82k_infeasibility_variants.py \
    --out-dir data/scratch/debug_82k_basecase

source $HOME/.local/coinhsl/riker/env.sh   # sets IPOPT_LINEAR_SOLVER=ma57, IPOPT_HSL_LIBRARY
export JULIA_DEPOT_PATH=$PWD/.julia_depot_riker OPENBLAS_NUM_THREADS=1
D=data/scratch/debug_82k_basecase
for v in island_texas2k island_west10k island_east70k east_fix_rates east_fix_topo east_fix_shunt; do
  .software/bin/julia --project=julia/lockfiles/riker julia/debug_basecase.jl \
      pipeline_dc $D/${v}_case.json $D/$v 3000 > $D/$v.stdout 2>&1
  grep -h SUMMARY $D/$v.stdout
done

# Whole-case DC/AC OPF on raw .m and pipeline JSON (about 1 h, run in Slurm):
sbatch configs/slurm/riker_activsg82k_basecase_debug.sbatch
```

- **`julia/debug_basecase.jl` modes:**
  - `raw` (MATPOWER `.m`): runs DC OPF, AC PF and AC OPF.
  - `pipeline` (case JSON through `to_powermodels_data`): runs DC OPF and AC OPF.
  - `pipeline_dc`: runs DC OPF only.
- **Output:** each solve prints one `SUMMARY` JSON line and writes an Ipopt log
  to `<out_prefix>_{dcopf,acopf}.ipopt.log`.
- **Runtime:** the DC OPF runs on the separate interconnections take seconds to
  a few minutes, so they are acceptable on a login node.
