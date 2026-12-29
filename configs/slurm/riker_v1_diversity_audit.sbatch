#!/bin/bash
#SBATCH -J pgdf_v1_diversity
#SBATCH -A LRN116
#SBATCH -p batch
#SBATCH --qos=normal
#SBATCH -N 1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=64
#SBATCH -t 08:00:00
#SBATCH -o /lustre/orion/lrn116/proj-shared/mlupopa/OPF/power_grid_data_factory/data/scratch/logs/slurm-%x-%j.out
#SBATCH -e /lustre/orion/lrn116/proj-shared/mlupopa/OPF/power_grid_data_factory/data/scratch/logs/slurm-%x-%j.err

# Restores the two shards absent from rounds 6 and 8, re-reduces rounds 6, 8 and 10,
# then audits rounds 0-12. Resumable: resubmit after a failure.
set -euo pipefail
ulimit -c 0

ROOT=/lustre/orion/lrn116/proj-shared/mlupopa/OPF/power_grid_data_factory
PY=$ROOT/.venv-riker/bin/python
CAMPAIGN=ultrascale_3b
CONFIG=configs/campaign_ultrascale_3b.yaml
POLICY=configs/campaign_execution_tiers_3b.yaml
SUM=$ROOT/data/outputs/campaigns/$CAMPAIGN/round_summaries
WORK=$ROOT/data/outputs/repairs/v1_absent_shards
WORKERS=${WORKERS:-64}
STAGES=${STAGES:-"prepare solve install reduce audit"}

cd "$ROOT"
unset PYTHONUSERBASE PYTHONNOUSERSITE
export PYTHONPATH="$ROOT/src:$ROOT/scripts" OPENBLAS_NUM_THREADS=1 JULIA_NUM_THREADS=1
export PGDF_JULIA_BIN=$ROOT/.software/bin/julia PGDF_JULIA_PROJECT_DIR=$ROOT/julia/lockfiles/riker
export JULIA_DEPOT_PATH=$ROOT/.julia_depot_riker
source "$HOME/.local/coinhsl/riker/env.sh"
mkdir -p "$WORK/parts" "$WORK/done" "$WORK/backup"

stage() { [[ " $STAGES " == *" $1 "* ]] && echo "[$(date -u +%FT%TZ)] $1"; }

if stage prepare; then
  "$PY" - "$SUM" "$WORK" <<'EOF'
import sys
from itertools import islice
from pathlib import Path

summaries, work = map(Path, sys.argv[1:])
with (summaries / "round_008_selected_candidates.jsonl").open(encoding="utf-8") as handle:
    rows = [line.strip() + "\n" for line in islice(handle, 564, None, 8192)]
assert len(rows) == 1473, len(rows)
(work / "selected_00564.jsonl").write_text("".join(rows), encoding="utf-8")
for part in range(64):
    (work / "parts" / f"part_{part:02d}.jsonl").write_text("".join(rows[part::64]), encoding="utf-8")
EOF
fi

if stage solve; then
  export ROOT PY WORK CONFIG POLICY
  seq -w 0 63 | xargs -P "$WORKERS" -I{} bash -c '
    [[ -f "$WORK/done/{}" ]] && exit 0
    "$PY" scripts/run_campaign_ac_opf_round.py --campaign-id "r008_s00564_part_{}" --round-index 8 \
      --selected-candidates-jsonl "$WORK/parts/part_{}.jsonl" --config "$CONFIG" --execution-policy "$POLICY" \
      --runs-root "$WORK/runs/part_{}" --timeout-s 1800 --linear-solver-fallbacks ma27,ma57 \
      --continue-on-error --max-failure-fraction 1.0 --resume > "$WORK/parts/part_{}.log" 2>&1 \
      && touch "$WORK/done/{}"'
fi

if stage install; then
  "$PY" - "$ROOT" "$WORK" "$POLICY" "$CONFIG" <<'EOF'
import json
import shutil
import sys
from pathlib import Path

import rebuild_round_shard_summaries as rebuild

root, work = Path(sys.argv[1]), Path(sys.argv[2])
policy_path, config = sys.argv[3:]
summaries = root / "data/outputs/campaigns/ultrascale_3b/round_summaries"
runs = root / "data/outputs/runs_3b"
policy = rebuild.load_execution_policy(root / policy_path)
bands = rebuild._load_bands(root, config)

selected = work / "selected_00564.jsonl"
candidates = [json.loads(line) for line in selected.open(encoding="utf-8")]
enabled = {c["candidate_id"] for c in candidates if rebuild.settings_for_case(policy, c["case_id"], 1800.0).enabled}
lines = {}
for path in sorted(work.glob("runs/part_*/ac_opf/samples.jsonl")):
    for line in path.open(encoding="utf-8"):
        lines[json.loads(line)["candidate_id"]] = line
assert set(lines) == enabled, (len(lines), len(enabled))

target = runs / "mapreduce_round_008/shard_00564/ac_opf"
target.mkdir(parents=True, exist_ok=True)
rebuild._atomic_write_text(target / "samples.jsonl", "".join(lines.values()))
rebuild._atomic_write_text(target / "shard_manifest.json", json.dumps({
    "schema_version": "1.1", "samples_file": "samples.jsonl", "sample_count": len(lines),
    "campaign_id": "ultrascale_3b__r008__s00564", "round_index": 8, "solved_count": len(lines),
    "failed_count": 0, "skipped_count": len(candidates) - len(lines)}, indent=2) + "\n")
shutil.copyfile(selected, summaries / "round_008_shards/selected_00564.jsonl")

for round_index, shard in ((8, "00564"), (6, "00212")):
    shard_id = f"ultrascale_3b__r{round_index:03d}__s{shard}"
    counts = rebuild.rebuild_shard(root, "ultrascale_3b", round_index, shard_id, runs, bands, policy, policy_path, 1800.0)
    print(shard_id, json.dumps(counts))
    assert counts["legacy_cost_records"] == counts["malformed_rows"] == 0
    ids_path = summaries / f"round_{round_index:03d}_shards/shard_campaign_ids.txt"
    ids = set(ids_path.read_text(encoding="utf-8").split())
    if shard_id not in ids:
        shutil.copy2(ids_path, work / "backup" / f"round_{round_index:03d}_shard_campaign_ids.txt")
        rebuild._atomic_write_text(ids_path, "\n".join(sorted(ids | {shard_id})) + "\n")
    assert len(ids | {shard_id}) == 8192
shutil.copyfile(selected, root / "data/outputs/campaigns/ultrascale_3b__r008__s00564/contingency_portfolio.parquet.jsonl")
EOF
fi

if stage reduce; then
  for r in 006 008 010; do
    cp -n "$SUM/round_${r}_mapreduce_reduce_report.json" "$WORK/backup/" || true
    "$PY" scripts/reduce_campaign_shards.py --campaign-id "$CAMPAIGN" --round-index "$((10#$r))" --config "$CONFIG" \
      --shard-campaign-ids-file "$SUM/round_${r}_shards/shard_campaign_ids.txt" --force >/dev/null &
  done
  for pid in $(jobs -p); do wait "$pid"; done
fi

if stage audit; then
  "$PY" scripts/analyze_campaign_diversity.py --campaign-id "$CAMPAIGN" --rounds 0-12 --workers "$WORKERS" \
    --config configs/diversity_analysis.yaml --output-dir data/reports/diversity/$CAMPAIGN/v1_r000_r012
fi
echo "[$(date -u +%FT%TZ)] complete"
