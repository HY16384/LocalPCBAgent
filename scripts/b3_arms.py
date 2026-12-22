"""The arms on the B2 block tasks, the same wall-clock each. Since C1 the search arm makes the random arm's kicks itself; B3's random runs still show in the table.

    b3_arms.py run TASK ARM [--seconds 900] [--seed 0]     ARM: rules, search, gemma; --runs DIR and --tasks DIR for other folders
    b3_arms.py table                                       every finished run, with checkpoints every 5 minutes
Block-net routing (mm + 7.5 per via over the block's own nets) and clean.terms are reported apart from the full score.
"""
import argparse, json, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pcb_agent import clean, policies
from pcb_agent.board import Board
from pcb_agent.evaluate import VIA_COST_MM
from pcb_agent.loop import Harness, Limits
from pcb_agent.model import GemmaKick, Model
from pcb_agent.project import board_file
from pcb_agent.search import Layout
from pcb_agent.spec import Spec
TASKS, RUNS, STEP = ROOT / "runs/b2/tasks", ROOT / "runs/c1b/runs", 300
ARMS = ("rules", "search", "gemma", "random")


def run(task, arm, seconds, seed, model):
    if arm == "rules":
        policy = policies.Manager(seed, escapes=0)   # its fast pass, with its revert of edits that add errors
    else:
        policy = Layout(seed, GemmaKick(Model(model, seed)) if arm == "gemma" else None, seconds)
    h = Harness(TASKS / task / "board", RUNS / arm / task, Limits(seconds=seconds, **getattr(policy, "limits", {})), Spec.load(TASKS / task / "spec.json"))
    policy.tools = h.tools
    try:
        print(json.dumps(h.run(policy)))
    finally:
        h.log(type="search", trace=getattr(policy, "trace", []))


def table():
    five = lambda s: tuple(s)
    for task in sorted(p.name for p in TASKS.iterdir() if p.is_dir()):
        ref, spec = json.loads((TASKS / task / "reference.json").read_text()), Spec.load(TASKS / task / "spec.json")
        refs = spec.scope.allowed_refs
        print(f"{task}: designer block nets {ref['routing_mm']} mm, score {ref['score']}, terms {ref['terms']}")
        for arm in ARMS:
            f = RUNS / arm / task / "log.jsonl"
            log = [json.loads(l) for l in f.read_text().splitlines()] if f.exists() else []
            if not (end := next((r for r in log if r["type"] == "finish"), None)):
                continue
            b = Board(board_file(RUNS / arm / task / "best"))
            cost = sum(b.length(n) + VIA_COST_MM * b.vias(n) for n in ref["nets"])
            timeline = [(0, five(end["start"]))] + [(r["elapsed_s"], five(r["best"])) for r in log if r["type"] == "transaction"]
            last = max((r["elapsed_s"] for r in log if r.get("verdict") == "best"), default=0)
            marks = range(STEP, int(end["seconds"]) + STEP, STEP)   # a run that stopped early keeps its final score
            best = five(end["best"])
            print(f"  {arm:7} open {end['start'][1]:2}->{best[1]:2}  added {best[0]}  errors {best[2]}  rules {best[3]}  score {best[-1]:7.1f}  block nets {cost:6.1f} mm"
                  f" = {100 * cost / ref['routing_mm']:4.0f}%  terms {clean.terms(b, refs, spec.decouple)}  best at {last:4.0f}/{end['seconds']:.0f} s  {end['stop']}"
                  + "".join(f"  | {m // 60} min {(s := [s for t, s in timeline if t <= m][-1])[1]}o/{s[-1]:.0f}" for m in marks))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=("run", "table"))
    p.add_argument("task", nargs="?")
    p.add_argument("arm", nargs="?", choices=ARMS[:3])
    p.add_argument("--seconds", type=float, default=900)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--model", default="gemma4:12b-it-qat")
    p.add_argument("--runs", type=Path, default=RUNS)
    p.add_argument("--tasks", type=Path, default=TASKS)
    a = p.parse_args()
    RUNS, TASKS = a.runs.resolve(), a.tasks.resolve()
    run(a.task, a.arm, a.seconds, a.seed, a.model) if a.what == "run" else table()
