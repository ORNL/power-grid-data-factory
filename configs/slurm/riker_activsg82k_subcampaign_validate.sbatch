#!/bin/bash
#SBATCH -J pgdf_82k_sub_validate
#SBATCH -A LRN116
#SBATCH -p batch
#SBATCH --qos=normal
#SBATCH -N 1
#SBATCH --ntasks-per-node=4
#SBATCH --cpus-per-task=1
#SBATCH -t 12:00:00
#SBATCH -o /lustre/orion/lrn116/proj-shared/mlupopa/OPF/power_grid_data_factory/data/scratch/logs/slurm-%x-%j.out
#SBATCH -e /lustre/orion/lrn116/proj-shared/mlupopa/OPF/power_grid_data_factory/data/scratch/logs/slurm-%x-%j.err
# Pre-launch check for the three ACTIVSg82k sub-campaigns: DC OPF, AC PF and AC OPF
# on the unperturbed base case of each (raw .m, load_scale as noted).
#   lane 0: activsg82k_rate_fix  load 1.00
#   lane 1: activsg82k_topo_fix  load 1.00
#   lane 2: activsg82k           load 0.75 (load_cap075 upper bound)
#   lane 3: activsg82k           load 0.70 (load_cap075 typical low end)

set -euo pipefail
ulimit -c 0
ROOT=/lustre/orion/lrn116/proj-shared/mlupopa/OPF/power_grid_data_factory
cd "$ROOT"
OUT=${OUT:-$ROOT/data/scratch/debug_82k_subcampaigns}
MAX_ITER=${MAX_ITER:-3000}
export JULIA_DEPOT_PATH=$ROOT/.julia_depot_riker OPENBLAS_NUM_THREADS=1 JULIA_NUM_THREADS=1
unset IPOPT_LINEAR_SOLVER
source "$HOME/.local/coinhsl/riker/env.sh"   # sets IPOPT_LINEAR_SOLVER=ma57, IPOPT_HSL_LIBRARY
mkdir -p "$OUT"
echo "[$(date -u +%FT%TZ)] JOB=$SLURM_JOB_ID max_iter=$MAX_ITER linear_solver=$IPOPT_LINEAR_SOLVER"

export ROOT OUT MAX_ITER
srun --ntasks=4 bash -c '
set -euo pipefail
T=$ROOT/external/tamu
case $SLURM_PROCID in
  0) args=(raw $T/activsg82k_rate_fix/extracted/case_SyntheticUSA_rate_fix.m $OUT/raw_rate_fix $MAX_ITER 1.0) ;;
  1) args=(raw $T/activsg82k_topo_fix/extracted/case_SyntheticUSA_topo_fix.m $OUT/raw_topo_fix $MAX_ITER 1.0) ;;
  2) args=(raw $T/activsg82k/extracted/case_SyntheticUSA.m $OUT/raw_82k_load075 $MAX_ITER 0.75) ;;
  3) args=(raw $T/activsg82k/extracted/case_SyntheticUSA.m $OUT/raw_82k_load070 $MAX_ITER 0.70) ;;
esac
$ROOT/.software/bin/julia --project=$ROOT/julia/lockfiles/riker $ROOT/julia/debug_basecase.jl "${args[@]}" \
  > ${args[2]}.stdout 2>&1 || echo "lane $SLURM_PROCID exit $?"
echo "lane $SLURM_PROCID done $(date -u +%FT%TZ)"
'
for f in "$OUT"/*.stdout; do echo "== $f"; grep SUMMARY "$f" || true; done
