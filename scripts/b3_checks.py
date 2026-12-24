"""B3 checks before the benchmark.

    b3_checks.py rank [TASK]    route 10 search layouts (6 near-optimal, 4 spread out) and compare placement_cost with the routed score; draw the best ones
    b3_checks.py kicks [TASK]   5 gemma4 kick proposals on the start board: do they parse, are they legal, how long does one take
"""
import collections, json, random, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pcb_agent import clean
from pcb_agent.board import Board
from pcb_agent.evaluate import VIA_COST_MM, drc, problems, score
from pcb_agent.loop import Harness, Limits
from pcb_agent.model import GemmaKick, Model
from pcb_agent.project import board_file, copy_project
from pcb_agent.render import render_to_png
from pcb_agent.search import Search
from pcb_agent.spec import Spec
from pcb_agent.tools import Rejected, Tools
TASKS, OUT = ROOT / "runs/b2/tasks", ROOT / "runs/b3/checks"


def ranks(v):
    order = sorted(range(len(v)), key=lambda i: v[i])
    out = [0] * len(v)
    for k, i in enumerate(order):
        out[i] = k
    return out


def spearman(a, b):
    ra, rb, n = ranks(a), ranks(b), len(a)
    return 1 - 6 * sum((x - y) ** 2 for x, y in zip(ra, rb)) / (n * (n * n - 1))


def rank(task, n=None):
    """With n: only n near-optimal layouts, into <task>-n, to see what gets refused and which errors routing adds."""
    src, spec = TASKS / task / "board", Spec.load(TASKS / task / "spec.json")
    nets, refs, d0 = json.loads((TASKS / task / "reference.json").read_text())["nets"], spec.scope.allowed_refs, drc(board_file(TASKS / task / "board"))
    s = Search(Tools(src, spec), refs)
    plan = [(30000, seed) for seed in range(int(n))] if n else [(30000, seed) for seed in range(6)] + [(k, 10 + i) for i, k in enumerate((300, 1500, 5000, 12000))]
    out = OUT / (f"{task}-{n}" if n else task)
    rows = []
    for i, (steps, seed) in enumerate(plan):
        lay, pc, _ = s.anneal({}, random.Random(seed), steps)
        work = out / f"{i:02}"
        copy_project(src, work)
        t = Tools(work, spec)
        t.known = d0
        began = time.monotonic()
        try:
            t.call("place_layout", {"moves": s.moves(lay)})
            d = drc(board_file(work))
            sc = score(Board(board_file(work)), d, spec, d0)
        except Rejected as e:
            rows.append(dict(i=i, steps=steps, placement_cost=round(pc, 1), refused=str(e)[:200], s=round(time.monotonic() - began)))
            print(json.dumps(rows[-1]), flush=True)
            continue
        b = Board(board_file(work))
        block = sum(b.length(n) + VIA_COST_MM * b.vias(n) for n in nets)
        added = collections.Counter(p.split(":")[0] for p in problems(d, d0, 99) if p.startswith("new "))
        rows.append(dict(i=i, steps=steps, placement_cost=round(pc, 1), score=list(sc), block_mm=round(block, 1), terms=clean.terms(b, refs),
                         search=s.terms(lay), added=dict(added), open=[p[6:70] for p in problems(d, d0, 99) if p.startswith("open")], s=round(time.monotonic() - began)))
        print(json.dumps(rows[-1]), flush=True)
    (out / "rank.json").write_text(json.dumps(rows, indent=1))
    print(f"refused {sum('refused' in r for r in rows)} of {len(rows)}")
    if n:
        return
    rows = [r for r in rows if "score" in r]
    if len(rows) < 3:
        return
    pc = [r["placement_cost"] for r in rows]
    for name, key in (("score tuple", lambda r: tuple(r["score"])), ("score[-1]", lambda r: r["score"][-1]), ("block-net mm", lambda r: r["block_mm"])):
        print(f"Spearman placement_cost vs {name}: all {spearman(pc, [key(r) for r in rows]):+.2f}", end="")
        top = [r for r in rows if r["steps"] == 30000]
        print(f", near-optimal only {spearman([r['placement_cost'] for r in top], [key(r) for r in top]):+.2f}" if len(top) > 2 else "")
    for r in sorted(rows, key=lambda r: r["placement_cost"])[:3] + sorted(rows, key=lambda r: tuple(r["score"]))[:1]:
        png = OUT / task / f"{r['i']:02}-placement.png"
        render_to_png(board_file(OUT / task / f"{r['i']:02}"), str(png), dict(view="placement", parts=refs, fence=spec.scope.allowed_bbox))
        print("drawn", png)


def kicks(task, model="gemma4:12b-it-qat", n=5):
    spec = Spec.load(TASKS / task / "spec.json")
    h = Harness(TASKS / task / "board", OUT / task / "kicks", Limits(), spec)
    h.current_score = h.best_score = h.evaluate()
    h.start_drc = h.tools.known
    obs = h.observe()
    k, s = GemmaKick(Model(model, 0)), Search(h.tools, spec.scope.allowed_refs)
    for i in range(n):
        began = time.monotonic()
        ops, lay = k.propose(s, obs, {})
        k.pending = None
        print(json.dumps(dict(i=i, s=round(time.monotonic() - began, 1), ops=ops, legal=s.legal(lay, s.refs, roomy=False), cost=round(s.cost(lay), 1), why=k.m.note, **k.stats)), flush=True)
        k.stats.clear()


if __name__ == "__main__":
    {"rank": rank, "kicks": kicks}[sys.argv[1]](*(sys.argv[2:] or ["tof-block"]))
