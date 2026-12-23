"""After Phase 2: Claude's own boards (arm A) with the engine cleaning up the routing only. No model, no part moves.

    p2_cleanup.py run      every arm A board of runs/p2, three at a time, into runs/p2/cleanup
    p2_cleanup.py blind    before and after under random letters in runs/p2/cleanup-blind; key.json says which is which
    p2_cleanup.py table    both by the rubric
"""
import json, random, sys
from concurrent.futures import ProcessPoolExecutor
from p2_arms import OUT, better, board, elsewhere
from pcb_agent import render
from pcb_agent.board import Board
from pcb_agent.evaluate import VIA_COST_MM, drc, score
from pcb_agent.loop import Harness, Limits
from pcb_agent.policies import Scripted
from pcb_agent.project import board_file
from pcb_agent.spec import Spec

SECONDS, SEEN = 900, 4   # SEEN: nets highlighted in a picture, the most it can draw
GROUPS = sorted(p.name for p in (OUT / "runs").iterdir())
before, after = lambda g: OUT / "runs" / g / "A/best", lambda g: OUT / "cleanup" / g / "best"
task = lambda g: g.rpartition("-s")[0]
length = lambda b, n: b.length(n) + VIA_COST_MM * b.vias(n)


def run(g):
    """max_non_improving=1: a reroute that does not help is taken back at once, so every step starts from the best board."""
    limits = Limits(max_non_improving=1, stall_limit=10 ** 6, transactions=10 ** 6, seconds=SECONDS)
    out = Harness(before(g), OUT / "cleanup" / g, limits, Spec.load(OUT / "runs" / g / "spec.json"), drc(board_file(board(task(g))))).run(Scripted())
    if Board(board_file(before(g))).poses != Board(board_file(after(g))).poses:
        raise SystemExit(f"{g}: a part moved")
    return g, {k: out[k] for k in ("stop", "transactions", "start", "best", "seconds")}


def blind():
    out, key = OUT / "cleanup-blind", {}
    out.mkdir()   # a second draw would make the first ranking worthless
    for g in GROUPS:
        scope, old, new = Spec.load(OUT / "runs" / g / "spec.json").scope, Board(board_file(before(g))), Board(board_file(after(g)))
        x0, y0, x1, y1 = scope.place_bbox
        nets = sorted((n for n in scope.allowed_nets if n not in old.zone_nets and len(old.pads[n]) > 1), key=lambda n: -abs(length(old, n) - length(new, n)))[:SEEN]
        for x, (name, b) in zip("XY", random.SystemRandom().sample([("before", old), ("after", new)], 2)):
            (out / g).mkdir(exist_ok=True)
            render.render_to_png(b, out / g / f"{x}.png", dict(parts=scope.allowed_refs, fence=scope.place_bbox, bbox=[x0 - 2, y0 - 2, x1 + 2, y1 + 2], size=1400, target=nets[0], blockers=nets[1:]))
            key[f"{g}/{x}"] = name
    (out / "key.json").write_text(json.dumps(key, indent=1))


def table():
    for g in GROUPS:
        t = task(g)
        rubric, start, rest, nets = Spec.load(OUT / "tasks" / t / "spec.json"), drc(board_file(board(t))), elsewhere(t), json.loads((OUT / "tasks" / t / "reference.json").read_text())["nets"]
        (a, old), (b, new) = ((Board(board_file(p)), score(Board(board_file(p)), drc(board_file(p)), rubric, start)) for p in (before(g), after(g)))
        print(f"{g}: {old[:4]} {old[4] - rest:.1f} -> {new[:4]} {new[4] - rest:.1f} ({100 * (new[4] - old[4]) / (old[4] - rest):+.1f}%), vias {sum(map(a.vias, nets))} -> {sum(map(b.vias, nets))}, "
              f"{'better' if better(new, old, rest) else 'worse' if better(old, new, rest) else 'tied'}; " + ", ".join(f"{n} {length(a, n):.1f} -> {length(b, n):.1f}" for n in nets if abs(length(a, n) - length(b, n)) > .5))


if __name__ == "__main__":
    if sys.argv[1:] == ["run"]:
        with ProcessPoolExecutor(3) as pool:
            for r in pool.map(run, GROUPS):
                print(*r, flush=True)
    else:
        {"blind": blind, "table": table}[sys.argv[1]]()
