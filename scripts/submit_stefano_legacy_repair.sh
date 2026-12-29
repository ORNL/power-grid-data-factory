#!/bin/bash
# Submit a resumable AC-OPF repair for candidates prepared by
# prepare_stefano_legacy_repair.py. Results stay in an isolated runs tree.
set -euo pipefail

ROOT=/lustre/orion/lrn116/proj-shared/mlupopa/OPF/power_grid_data_factory
REPAIR_ID=${REPAIR_ID:-stefano_legacy_v1}
WORK=$ROOT/data/outputs/repairs/$REPAIR_ID
SLOTS=${SLOTS:-10}
SHARD_COUNT=${SHARD_COUNT:-4096}
FIRST_DEP=${FIRST_DEP:-none}
CANDIDATES=$WORK/candidates.jsonl
PREPARE_MANIFEST=$WORK/prepare_manifest.json
EXTRACTION_MANIFEST=$WORK/extraction_manifest.json

cd "$ROOT"
[[ -s "$CANDIDATES" ]] || { echo "Missing candidates: $CANDIDATES" >&2; exit 2; }
[[ -s "$EXTRACTION_MANIFEST" ]] || { echo "Extraction incomplete: $EXTRACTION_MANIFEST" >&2; exit 2; }
cp "$EXTRACTION_MANIFEST" "$PREPARE_MANIFEST"
# The repair job reads its candidates under this name.
ln -f "$CANDIDATES" "$WORK/failed_candidates.jsonl"

PREV=$FIRST_DEP
for cycle in $(seq 1 "$SLOTS"); do
  DEP_ARGS=()
  [[ "$PREV" != none ]] && DEP_ARGS=(--dependency="afterany:$PREV")
  PREV=$(sbatch --parsable "${DEP_ARGS[@]}" \
    --job-name="pgdf_stefano_legacy_s${cycle}" \
    --export="ALL,REPAIR_ID=$REPAIR_ID,ROUNDS=0,MAX_ROUND=0,ALL_CASES=1,SELECT=legacy-quadratic,RUN_MERGE=0,APPLY_MERGE=0,SHARD_COUNT=$SHARD_COUNT,TIMEOUT_S=7200,CAMPAIGN_PREFIX=$REPAIR_ID" \
    configs/slurm/riker_repair_activsg2000_case300.sbatch)
  PREV=${PREV%%;*}
  echo "slot=$cycle job=$PREV"
done
echo "tail=$PREV"
