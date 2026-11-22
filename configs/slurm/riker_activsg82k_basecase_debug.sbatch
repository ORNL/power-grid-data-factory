#!/bin/bash
#SBATCH -J pgdf_82k_basecase_debug
#SBATCH -A LRN116
#SBATCH -p batch
#SBATCH --qos=normal
#SBATCH -N 1
#SBATCH --ntasks-per-node=6
#SBATCH --cpus-per-task=1
#SBATCH -t 12:00:00
#SBATCH -o /lustre/orion/lrn116/proj-shared/mlupopa/OPF/power_grid_data_factory/data/scratch/logs/slurm-%x-%j.out
#SBATCH -e /lustre/orion/lrn116/proj-shared/mlupopa/OPF/power_grid_data_factory/data/scratch/logs/slurm-%x-%j.err

# Unmodified base case (load 1.0) diagnostics for activsg82k = activsg70k + activsg10k + activsg2000 islands.
# Lanes: raw .m (DC OPF, AC PF, AC OPF) for 82k/70k/10k/2000; pipeline-converted JSON AC OPF for 82k/70k.

set -euo pipefail
ulimit -c 0
ROOT=/lustre/orion/lrn116/proj-shared/mlupopa/OPF/power_grid_data_factory
cd "$ROOT"
OUT=${OUT:-$ROOT/data/scratch/debug_82k_basecase}
MAX_ITER=${MAX_ITER:-3000}
export JULIA_DEPOT_PATH=$ROOT/.julia_depot_riker OPENBLAS_NUM_THREADS=1 JULIA_NUM_THREADS=1
unset IPOPT_LINEAR_SOLVER
source "$HOME/.local/coinhsl/riker/env.sh"   # sets IPOPT_LINEAR_SOLVER=ma57, IPOPT_HSL_LIBRARY
mkdir -p "$OUT"
echo "[$(date -u +%FT%TZ)] JOB=$SLURM_JOB_ID max_iter=$MAX_ITER linear_solver=$IPOPT_LINEAR_SOLVER"

export ROOT OUT MAX_ITER
srun --ntasks=6 bash -c '
set -euo pipefail
T=$ROOT/external/tamu
case $SLURM_PROCID in
  0) args=(raw $T/activsg82k/extracted/case_SyntheticUSA.m $OUT/raw_82k) ;;
  1) args=(pipeline $OUT/activsg82k_case.json $OUT/pipeline_82k) ;;
  2) args=(raw $T/activsg70k/extracted/case_ACTIVSg70k.m $OUT/raw_70k) ;;
  3) args=(pipeline $OUT/activsg70k_case.json $OUT/pipeline_70k) ;;
  4) args=(raw $T/activsg10k/extracted/case_ACTIVSg10k.m $OUT/raw_10k) ;;
  5) args=(raw $T/activsg2000/extracted/case_ACTIVSg2000.m $OUT/raw_2000) ;;
esac
$ROOT/.software/bin/julia --project=$ROOT/julia/lockfiles/riker $ROOT/julia/debug_basecase.jl "${args[@]}" $MAX_ITER \
  > ${args[2]}.stdout 2>&1 || echo "lane $SLURM_PROCID exit $?"
echo "lane $SLURM_PROCID done $(date -u +%FT%TZ)"
'
grep -h SUMMARY "$OUT"/*.stdout || true
