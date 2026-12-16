#!/bin/sh
# One run per board, one at a time because the model needs the whole GPU:
#   m2_compare.sh LABEL SECONDS "MODEL OPTIONS" BOARD...     e.g.  m2_compare.sh qwen-text 600 "--model qwen3.5:9b" tof fpga
cd "$(dirname "$0")/.." || exit 1
label=$1 secs=$2 opts=$3; shift 3
mkdir -p runs/m2
for b in "$@"; do
  .venv/bin/python -m pcb_agent.loop "runs/m0/src/$b" "runs/m2/$b-$label" --policy model $opts --seconds "$secs" --transactions 1000 --stall-limit 1000 > "runs/m2/$b-$label.txt" 2>&1
  .venv/bin/python scripts/m2_summary.py "runs/m2/$b-$label"
done
