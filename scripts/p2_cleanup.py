"""Claude's own boards (drafts), adjusted by the engine. No model. PHASE3_PLAN.md, step 1.

routing: only reroutes, no part moves. wiggle: shifts, then moves parts on a leash, then reroutes; its placement counts only if the board
ends with fewer faults than after routing, or more than 2% cheaper.

    p2_cleanup.py run routing|wiggle   every draft, three at a time, into runs/p2/cleanup or runs/p2/wiggle
    p2_cleanup.py blind                routing and wiggle under random letters in runs/p2/wiggle-blind; key.json says which is which
    p2_cleanup.py table                draft, routing and wiggle by the rubric
"""
import functools, json, random, sys
from concurrent.futures import ProcessPoolExecutor
from p2_arms import OUT, ROOT, better
from pcb_agent import render
from pcb_agent.board import Board
from pcb_agent.evaluate import VIA_COST_MM, drc, routing_cost, score
from pcb_agent.loop import Harness, Limits
from pcb_agent.policies import Scripted
from pcb_agent.project import board_file
from pcb_agent.spec import Spec
from pcb_agent.wiggle import Leashed, Wiggle

SECONDS, SEEN = 900, 4   # SEEN: nets highlighted in a picture, the most it can draw
GROUPS = sorted(p.name for p in (OUT / "runs").iterdir())
CAMERA = "camera-smoke"   # the 5-turn draft of the smoke test, with open connections
OWNERS = {"C9": "U1.E8", "C10": "U1.C12"}   # what Claude's critic found on camera in Phase 1; its first spec left them out
DIRS = {"routing": OUT / "cleanup", "wiggle": OUT / "wiggle"}
task = lambda g: g.rpartition("-s")[0]
hand = lambda g: ROOT / "runs/c5m/tasks/hand/camera-block" if g == CAMERA else OUT / "tasks" / task(g)   # the rubric and the start board
before = lambda g: OUT / "smoke-1223-1056/best" if g == CAMERA else OUT / "runs" / g / "A/best"
after = lambda g, how="routing": DIRS[how] / g / "best"
length = lambda b, n: b.length(n) + VIA_COST_MM * b.vias(n)


def spec(g):
    if g != CAMERA:
        return Spec.load(OUT / "runs" / g / "spec.json")
    d = json.loads((ROOT / "runs/c5m/tasks/model/camera-block/spec.json").read_text())
    return Spec.parse({**d, "decouple": {**d["decouple"], **OWNERS}})


def adjust(how, draft, out, spec, start_drc, seed=0):
    """routing: max_non_improving=1 takes a reroute that does not help back at once, so every step starts from the best board."""
    policy = Scripted() if how == "routing" else Wiggle(seed, SECONDS)
    limits = Limits(**{**dict(max_non_improving=1, stall_limit=10 ** 6, transactions=10 ** 6), **getattr(policy, "limits", {})}, seconds=SECONDS)
    h = Harness(draft, out, limits, spec, start_drc)
    policy.tools = h.tools
    result = h.run(policy)
    if how == "wiggle":
        h.log(type="search", trace=policy.trace)
        s = Leashed(h.tools, h.tools.scope.allowed_refs, caps=policy.caps)
        if far := [r for r, mm in s.caps.items() if s.stray({}, r) > mm]:
            raise SystemExit(f"{out}: {far} left their pins")
    elif Board(board_file(draft)).poses != Board(board_file(out / "best")).poses:
        raise SystemExit(f"{out}: a part moved")
    return {k: result[k] for k in ("stop", "transactions", "start", "best", "seconds")}


def run(how, g):
    return g, adjust(how, before(g), DIRS[how] / g, spec(g), drc(board_file(hand(g) / "board")))


def faults_and_cost(g, folder):
    """(score by the rubric, the part of its cost that lies outside the block)."""
    p, old, nets = board_file(folder), Board(board_file(before(g))), json.loads((hand(g) / "reference.json").read_text())["nets"]
    return score(Board(p), drc(p), Spec.load(hand(g) / "spec.json"), drc(board_file(hand(g) / "board"))), routing_cost(old) - sum(length(old, n) for n in nets)


def blind():
    """Only where the wiggled placement counts: elsewhere there is nothing to choose."""
    out, key = OUT / "wiggle-blind", {}
    out.mkdir()   # a second draw would make the first ranking worthless
    for g in [*GROUPS, CAMERA]:
        (a, rest), (b, _) = (faults_and_cost(g, after(g, how)) for how in DIRS)
        if not better(b, a, rest):
            continue
        scope, old, new = spec(g).scope, *(Board(board_file(after(g, how))) for how in DIRS)
        x0, y0, x1, y1 = scope.place_bbox
        nets = sorted((n for n in scope.allowed_nets if n not in old.zone_nets and len(old.pads[n]) > 1), key=lambda n: -abs(length(old, n) - length(new, n)))[:SEEN]
        common = dict(parts=scope.allowed_refs, fence=scope.place_bbox, bbox=[x0 - 2, y0 - 2, x1 + 2, y1 + 2], size=1400)
        (out / g).mkdir()
        for x, (name, b) in zip("XY", random.SystemRandom().sample([("routing", old), ("wiggle", new)], 2)):
            side, = render.sides(b, scope.allowed_refs)
            render.render_to_png(b, out / g / f"{x}-placement.png", dict(common, active_layer=side))
            render.render_to_png(b, out / g / f"{x}-copper.png", dict(common, target=nets[0], blockers=nets[1:]))
            key[f"{g}/{x}"] = name
        print(g, "white, cyan, magenta, lime:", nets)
    (out / "key.json").write_text(json.dumps(key, indent=1))


def table():
    for g in [*GROUPS, CAMERA]:
        rubric, start, nets = Spec.load(hand(g) / "spec.json"), drc(board_file(hand(g) / "board")), json.loads((hand(g) / "reference.json").read_text())["nets"]
        old = Board(board_file(before(g)))
        rest = routing_cost(old) - sum(length(old, n) for n in nets)
        done = {}
        for how, folder in (("draft", before(g)), *((h, after(g, h)) for h in DIRS)):
            if not folder.exists():
                continue
            p = board_file(folder)
            b = Board(p)
            sc, moved = done.setdefault(how, score(b, drc(p), rubric, start)), {r: at for r, at in b.poses.items() if at != old.poses[r]}
            print(f"{g:13} {how:8} {sc[:4]} own cost {sc[4] - rest:.1f}, vias {sum(map(b.vias, nets))}, moved {len(moved)}, "
                  f"farthest {max((max(abs(x[0] - old.poses[r][0]), abs(x[1] - old.poses[r][1])) for r, x in moved.items()), default=0):.2f} mm, turned {sorted(r for r, x in moved.items() if (x[2] - old.poses[r][2]) % 360)}")
        if "wiggle" in done:
            print(f"{g:13} -> {'the wiggled placement' if better(done['wiggle'], done['routing'], rest) else 'routing only'}")


if __name__ == "__main__":
    if sys.argv[1] == "run":
        with ProcessPoolExecutor(3) as pool:
            for r in pool.map(functools.partial(run, sys.argv[2]), [g for g in [CAMERA, *GROUPS] if not (DIRS[sys.argv[2]] / g).exists()]):
                print(*r, flush=True)
    else:
        {"blind": blind, "table": table}[sys.argv[1]]()
