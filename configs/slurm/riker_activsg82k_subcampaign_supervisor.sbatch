#!/bin/bash
#SBATCH -J pgdf_82k_sub_sup
#SBATCH -A LRN116
#SBATCH -p batch
#SBATCH --qos=normal
#SBATCH -N 1
#SBATCH -n 1
#SBATCH --cpus-per-task=1
#SBATCH -t 00:05:00
#SBATCH -o /lustre/orion/lrn116/proj-shared/mlupopa/OPF/power_grid_data_factory/data/scratch/logs/slurm-%x-%j.out
#SBATCH -e /lustre/orion/lrn116/proj-shared/mlupopa/OPF/power_grid_data_factory/data/scratch/logs/slurm-%x-%j.err

# Self-chaining supervisor for the three ACTIVSg82k sub-campaigns
# (docs/activsg82k_base_case_infeasibility.md):
#   VARIANT=rate_fix     -> case activsg82k_rate_fix (10 East ratings restored)
#   VARIANT=topo_fix     -> case activsg82k_topo_fix (East topology restored)
#   VARIANT=load_cap075  -> case activsg82k as published, global_load_scale <= 0.75
# Usage: sbatch --export=ALL,VARIANT=rate_fix configs/slurm/riker_activsg82k_subcampaign_supervisor.sbatch
# The first cycle bootstraps the round inside the runner job; later cycles resume.

set -euo pipefail

ROOT=/lustre/orion/lrn116/proj-shared/mlupopa/OPF/power_grid_data_factory
SUPERVISOR_SCRIPT=$ROOT/configs/slurm/riker_activsg82k_subcampaign_supervisor.sbatch
RUNNER_SCRIPT=$ROOT/configs/slurm/riker_3b_round.sbatch
PYBIN=$ROOT/.venv-riker/bin/python
VARIANT=${VARIANT:?set VARIANT=rate_fix|topo_fix|load_cap075}
MAX_CYCLES=${MAX_CYCLES:-500}
CYCLE=${CYCLE:-1}

MAX_GLOBAL_LOAD_SCALE=
case "$VARIANT" in
  rate_fix)    CASES=activsg82k_rate_fix; SEED=710 ;;
  topo_fix)    CASES=activsg82k_topo_fix; SEED=720 ;;
  # SEED=700 matches activsg_hsl_full_3b: same topology variants, and the shared
  # data/derived/registries/topology/activsg82k registry is rewritten identically.
  load_cap075) CASES=activsg82k;          SEED=700; MAX_GLOBAL_LOAD_SCALE=0.75 ;;
  *) echo "Unknown VARIANT=$VARIANT" >&2; exit 2 ;;
esac
CAMPAIGN_ID=activsg82k_${VARIANT}_3b
RUNS_ROOT=data/outputs/runs_3b_activsg82k_${VARIANT}
ROUND_INDEX=0
CONFIG=configs/campaign_ultrascale_3b.yaml
# Sizing defaults: one case per sub-campaign, half of activsg_hsl_full_3b (2 cases).
BUDGET=${BUDGET:-216698}
PER_CASE=${PER_CASE:-217886}
SHARD_COUNT=${SHARD_COUNT:-8192}

export CAMPAIGN_ID ROUND_INDEX CONFIG RUNS_ROOT CASES SEED BUDGET PER_CASE SHARD_COUNT MAX_GLOBAL_LOAD_SCALE
export SOLVER_ID=powermodels_ac_opf_ipopt_campaign TIMEOUT_S=36000
export AUDIT_FRACTION=1.0 POWER_MODELS_LINEAR_SOLVERS=ma27,ma57
export EXECUTION_POLICY=configs/execution_policy_andes_exago_large_cases.yaml

ROUND_PAD=000
CAMPAIGN_ROOT=$ROOT/data/outputs/campaigns/$CAMPAIGN_ID
REPORT=$CAMPAIGN_ROOT/round_summaries/round_${ROUND_PAD}_mapreduce_reduce_report.json
SELECTED=$CAMPAIGN_ROOT/round_summaries/round_${ROUND_PAD}_selected_candidates.jsonl
SHARD_DIR=$CAMPAIGN_ROOT/round_summaries/round_${ROUND_PAD}_shards

if (( CYCLE > MAX_CYCLES )); then
  echo "MAX_CYCLES=$MAX_CYCLES exceeded; stopping without resubmission." >&2
  exit 1
fi

if [[ -s "$REPORT" ]] && "$PYBIN" -c 'import json,sys; sys.exit(0 if json.load(open(sys.argv[1])).get("ok") is True else 1)' "$REPORT"; then
  echo "[$(date -u +%FT%TZ)] $CAMPAIGN_ID round $ROUND_INDEX already reduced ok; supervisor stopping."
  exit 0
fi

if [[ -s "$SELECTED" ]]; then
  shard_count=$(find "$SHARD_DIR" -maxdepth 1 -type f -name 'selected_*.jsonl' 2>/dev/null | wc -l)
  (( shard_count == SHARD_COUNT )) || {
    echo "Expected $SHARD_COUNT saved shards under $SHARD_DIR; found $shard_count" >&2
    exit 2
  }
  export RESUME=1 RUN_BOOTSTRAP=0
  mode="resume shards=$shard_count"
else
  (( CYCLE == 1 )) || { echo "No selection after cycle 1 (bootstrap failed?): $SELECTED" >&2; exit 2; }
  export RESUME=1 RUN_BOOTSTRAP=1
  mode="bootstrap"
fi

mkdir -p "$ROOT/data/scratch/logs"
echo "[$(date -u +%FT%TZ)] $CAMPAIGN_ID cycle=$CYCLE/$MAX_CYCLES mode=$mode cases=$CASES load_cap=${MAX_GLOBAL_LOAD_SCALE:-none}"
ROUND_JOB=$(sbatch --parsable --export=ALL "$RUNNER_SCRIPT")
ROUND_JOB=${ROUND_JOB%%;*}
[[ "$ROUND_JOB" =~ ^[0-9]+$ ]] || { echo "Invalid runner job id: $ROUND_JOB" >&2; exit 1; }

if (( CYCLE < MAX_CYCLES )); then
  NEXT_JOB=$(sbatch --parsable \
    --dependency="afterany:$ROUND_JOB" \
    --export="ALL,VARIANT=$VARIANT,CYCLE=$((CYCLE + 1)),MAX_CYCLES=$MAX_CYCLES" \
    "$SUPERVISOR_SCRIPT")
  echo "[$(date -u +%FT%TZ)] submitted runner job=$ROUND_JOB next_supervisor=${NEXT_JOB%%;*}"
else
  echo "[$(date -u +%FT%TZ)] submitted runner job=$ROUND_JOB; cycle limit reached, no continuation queued"
fi
