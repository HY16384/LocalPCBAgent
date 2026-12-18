"""Compare policies on the local tasks, best Board Score first, at equal time and at equal edits (those the slowest policy managed; a policy that ran out of ideas doesn't count).
The designer's cost is only a yardstick.  m2_table.py [LABEL...]"""
import json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pcb_agent.board import Board
from pcb_agent.evaluate import VIA_COST_MM
from pcb_agent.project import board_file
runs = ROOT / "runs/m2/local"
five = lambda s: (0,) * (5 - len(s)) + tuple(s)   # ponytail: logs from before errors-added was scored read as 0 added
for task in sorted(p.name for p in (ROOT / "runs/m2/tasks").iterdir()):
    ref, rows = json.loads((ROOT / "runs/m2/tasks" / task / "reference.json").read_text()), []
    for label in sys.argv[1:] or sorted(p.name for p in runs.iterdir() if p.is_dir()):
        f = runs / label / task / "log.jsonl"
        log = [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []
        if end := next((r for r in log if r["type"] == "finish"), None):
            b = Board(board_file(runs / label / task / "best"))
            cost = sum(b.length(n) + VIA_COST_MM * b.vias(n) for n in ref["nets"])
            last = max((r["elapsed_s"] for r in log if r.get("verdict") == "best"), default=0)
            moves = [r["result"]["ok"] for r in log if r["type"] == "edit" and r["tool"] in ("place_near", "place_at", "place_group", "move_component", "rotate_component")]
            done, steps = 0, [(0, five(end["start"]))]   # (edits so far, best score so far)
            for t in (r for r in log if r["type"] == "transaction"):
                done += t["edits"]
                steps.append((done, five(t["best"])))
            rows.append((five(end["best"]), label, cost, last, end, sum(moves), len(moves), steps))
    equal = min((r[-1][-1][0] for r in rows if r[4]["stop"] != "escalate"), default=max((r[-1][-1][0] for r in rows), default=0))
    for best, label, cost, last, end, ok, n, steps in sorted(rows):
        at = [s for s in steps if s[0] <= equal][-1]
        print(f"{task:16} {label:18} added errors {best[0]}  open {five(end['start'])[1]:2}->{best[1]:2}  errors {five(end['start'])[2]}->{best[2]}  broken rules {best[3]}  block cost {cost:6.1f} "
              f"= {100 * cost / ref['designer_mm']:4.0f}% of designer{'' if not best[1] else ' (incomplete)'}  last gain {last:4.0f} of {end['seconds']:.0f} s  tx {end['transactions']:2}  edits {steps[-1][0]:3}  moves ok {ok}/{n}  {end['stop']}"
              f"  | after {at[0]} of {equal} edits: {at[1]}")
    print()
