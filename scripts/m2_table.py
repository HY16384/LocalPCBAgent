"""Compare policies on the local tasks, best Board Score first: at checkpoints every 5 minutes (a run that already stopped keeps its final score),
at equal edits (those the slowest policy managed; a policy that ran out of ideas doesn't count), and for Manager runs at the end of the fast pass.
The designer's cost is only a yardstick.  m2_table.py [LABEL...]"""
import json, os, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pcb_agent.board import Board
from pcb_agent.evaluate import VIA_COST_MM
from pcb_agent.project import board_file
runs = Path(os.environ.get("RUNS", ROOT / "runs/m2/local"))   # RUNS=folder for runs kept elsewhere
five = lambda s: (0,) * (5 - len(s)) + tuple(s)   # ponytail: logs from before errors-added was scored read as 0 added
STEP = 300   # seconds between checkpoints


def fast_pass_end(log):
    """Best score before a Manager's first escape: the first place_group after Scripted has rerouted anything. None for other runs."""
    rerouted, best = False, None
    for r in log:
        if r["type"] == "transaction":
            best = five(r["best"])
        elif r["type"] == "edit":
            if r["tool"].startswith("reroute"):
                rerouted = True
            elif r["tool"] == "place_group" and rerouted:
                return best
    return None


def at(timeline, t):
    return [s for when, s in timeline if when <= t][-1]
for task in sorted(p.name for p in (ROOT / "runs/m2/tasks").iterdir() if p.is_dir()):
    ref, rows = json.loads((ROOT / "runs/m2/tasks" / task / "reference.json").read_text()), []
    for label in sys.argv[1:] or sorted(p.name for p in runs.iterdir() if p.is_dir()):
        f = runs / label / task / "log.jsonl"
        log = [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []
        if end := next((r for r in log if r["type"] == "finish"), None):
            b = Board(board_file(runs / label / task / "best"))
            cost = sum(b.length(n) + VIA_COST_MM * b.vias(n) for n in ref["nets"])
            last = max((r["elapsed_s"] for r in log if r.get("verdict") == "best"), default=0)
            moves = [r["result"]["ok"] for r in log if r["type"] == "edit" and r["tool"] in ("place_near", "place_at", "place_group", "move_component", "rotate_component")]
            done, steps, timeline = 0, [(0, five(end["start"]))], [(0, five(end["start"]))]   # (edits or seconds so far, best score so far)
            for t in (r for r in log if r["type"] == "transaction"):
                done += t["edits"]
                steps.append((done, five(t["best"])))
                timeline.append((t["elapsed_s"], five(t["best"])))
            rows.append((five(end["best"]), label, cost, last, end, sum(moves), len(moves), steps, timeline, fast_pass_end(log)))
    equal = min((r[7][-1][0] for r in rows if r[4]["stop"] != "escalate"), default=max((r[7][-1][0] for r in rows), default=0))
    marks = range(STEP, int(max((r[4]["seconds"] for r in rows), default=0)) + 1, STEP)
    for best, label, cost, last, end, ok, n, steps, timeline, fast in sorted(rows):
        after = [s for s in steps if s[0] <= equal][-1]
        print(f"{task:16} {label:18} added errors {best[0]}  open {five(end['start'])[1]:2}->{best[1]:2}  errors {five(end['start'])[2]}->{best[2]}  broken rules {best[3]}  block cost {cost:6.1f} "
              f"= {100 * cost / ref['designer_mm']:4.0f}% of designer{'' if not best[1] else ' (incomplete)'}  last gain {last:4.0f} of {end['seconds']:.0f} s  tx {end['transactions']:2}  edits {steps[-1][0]:3}  moves ok {ok}/{n}  {end['stop']}"
              f"  | after {after[0]} of {equal} edits: {after[1]}"
              + "".join(f"  | {m // 60} min: {at(timeline, m)}" for m in marks) + (f"  | fast pass ended at {fast}" if fast else ""))
    print()
