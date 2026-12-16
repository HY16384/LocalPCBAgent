#!/bin/sh
# Run one policy on local tasks, each with the limits its task sets:   m2_local.sh LABEL "POLICY OPTIONS" [TASK...]
#   m2_local.sh mimo-text "--policy model --model mimo-v2.6:9b"
cd "$(dirname "$0")/.." || exit 1
label=$1 opts=$2; shift 2
[ $# -gt 0 ] || set -- $(ls runs/m2/tasks)
mkdir -p "runs/m2/local/$label"
for t in "$@"; do
  out="runs/m2/local/$label/$t"; rm -rf "$out"
  .venv/bin/python -m pcb_agent.loop "runs/m2/tasks/$t/board" "$out" --spec "runs/m2/tasks/$t/spec.json" $opts $(cat "runs/m2/tasks/$t/limits") --transactions 1000 --stall-limit 1000 > "$out.txt" 2>&1 || echo "$t FAILED: $(tail -1 "$out.txt")"
  .venv/bin/python scripts/m2_summary.py "$out"
done
