#!/bin/sh
# Run both policies side by side with the same time budget:  m1_compare.sh SECONDS BOARD...
cd "$(dirname "$0")/.." || exit 1
secs=$1; shift
for b in "$@"; do
  for p in scripted random; do
    rm -rf "runs/m1/compare/$b-$p"
    .venv/bin/python -m pcb_agent.loop "runs/m0/src/$b" "runs/m1/compare/$b-$p" --policy $p --seconds "$secs" --transactions 1000 --stall-limit 1000 > "runs/m1/$b-$p.txt" 2>&1 &
  done
  wait
done
