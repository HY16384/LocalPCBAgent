"""Build the Step B tasks: one block each where the ICs may move too, on the development boards.

The start is a scattered placement, routed once with default settings: connections may be open, but it adds no rule errors. The fixed parts, and all copper of nets outside the block, stay.
Every spec sets "cleanliness". reference.json holds the designer's score terms for the report only: a yardstick, not a goal.
A block only becomes a task if the router can finish the designer's own placement.    b2_blocks.py [TASK...]
"""
import json, math, random, shutil, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from m2_tasks import cost, route
from m2_vision import Place
from pcb_agent import clean
from pcb_agent.board import Board, outline
from pcb_agent.evaluate import drc, errors, open_nets, score
from pcb_agent.project import board_file, copy_project
from pcb_agent.spec import NetWidth, Scope, Spec
from pcb_agent.tools import Rejected, SNAP_MM, Tools, _free_spots

OUT, AWAY, MARGIN = ROOT / "runs/b2/tasks", 2.5, 2   # a small part starts at least AWAY mm from the designer's place; parts stay within MARGIN mm of the block's old area
width = lambda nets, w, neck, longest: dict(nets=nets, min_width_mm=w, neck_width_mm=neck, max_neck_mm=longest)
# Not used, because the router cannot finish even the designer's placement: the charger's converter U3 without its pours, and the FPGA board's ADC U53 and IMU U4.
BLOCKS = {   # name: (board, ICs, small parts, width rules, goal)
    "tof-block": ("tof", ["U1", "U2"], ["C1", "C3", "C5", "C6", "C7", "R1", "R2", "R3", "R4", "R5", "R6"],   # C2 and C4 serve the regulator U3, which stays
                  [width(["+1V8", "+3V3"], .2, .2, 2)], "Place and route the time-of-flight sensor U1, its level shifter U2 and their resistors and capacitors: short direct traces, few vias, tidy rows."),
    "monitor-block": ("battery-charger", ["U2"], ["C8", "C9", "C23", "R14", "R15", "R16", "R17", "R18", "R19"],
                      [width(["3V3"], .3, .2, 3)], "Place and route the voltage monitor U2 with its dividers and filter capacitors: short sense lines, few vias, tidy rows."),
    "camera-block": ("vl53l9cx", ["U2", "U3", "Y1"], ["C1", "C2", "C3", "C4", "C5", "C9", "C10", "R1", "R2", "R3", "R4", "R5", "R6", "R7"],   # the sensor U1 stays
                     [width(["+1V8", "+1V2"], .2, .2, 3)], "Place and route the regulator U2, the level shifter U3 and the oscillator Y1 with their resistors and capacitors: short direct traces, few vias, tidy rows."),
}


def scatter(t, at, ics, small, rng):
    """{ref: (dx, dy, turn)}: ICs shifted and turned a little or a lot, then each small part anywhere free in the block's area.
    `at` is the board without the block's own copper; a spot is free if the edit tools say so."""
    refs = [*ics, *small]
    yards = [at.shapes[r][0] for r in refs]
    x0, x1, y0, y1 = (f(getattr(y, a) + s * math.hypot(y.w, y.h) / 2 for y in yards) + s * MARGIN for a, f, s in (("x", min, -1), ("x", max, 1), ("y", min, -1), ("y", max, 1)))
    out, placed = {}, ()
    for r in refs:
        x, y = at.b.poses[r][:2]
        for _ in range(3000):
            to = (rng.uniform(-3, 3) + x, rng.uniform(-3, 3) + y) if r in ics else (rng.uniform(x0, x1), rng.uniform(y0, y1))
            if r not in ics and math.dist(to, (x, y)) < AWAY:
                continue
            change = (round(to[0] - x, 2), round(to[1] - y, 2), rng.choice((90, 180, 270) if r in ics else (0, 90, 180, 270)))
            want = (x + change[0], y + change[1])
            if _free_spots(at.b, r, want, change[2], 0, t.scope.allowed_nets, t.classes, t.scope, {*refs}, placed):
                out[r], placed = change, placed + ((r, want, change[2]),)
                break
        else:
            return None
    return out


def to_edge(b, bbox, near=4):
    """A box edge up to `near` mm inside the board edge moves out to it: a strip the router may not use but nothing else needs only refuses layouts."""
    pts = [p for way in outline(b) for p in way]
    edge = [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]
    return [e if 0 < (v - e) * (1 if i < 2 else -1) <= near else v for i, (v, e) in enumerate(zip(bbox, edge))]


def build(name):
    board, ics, small, rules, goal = BLOCKS[name]
    src, out, refs = ROOT / "runs/m0/src" / board, OUT / name, [*ics, *small]
    shutil.rmtree(out, ignore_errors=True)
    human, d0 = Board(board_file(src)), drc(board_file(src))
    nets = sorted({n for r in refs for n in human.nets_of(r) if len(human.pads[n]) > 1} - human.zone_nets)
    pts = [(p.x, p.y) for n in nets for p in human.pads[n]] + [p[3:5] for p in (human.yards[r] for r in refs)]
    bbox = to_edge(human, [round(f(v[i] for v in pts) + d, 1) for f, d in ((min, -4), (max, 4)) for i in (0, 1)])
    ruled = {n for r in rules for n in r["nets"]}
    spec = dict(version=1, goal=goal, cleanliness=True, scope=dict(allowed_refs=refs, allowed_nets=nets, allowed_bbox=bbox),
                hard_constraints=dict(net_width=rules, no_width_rule=sorted(set(nets) - ruled)))
    pcb = copy_project(src, out / "board")
    (out / "spec.json").write_text(json.dumps(spec, indent=1))
    s = Spec.load(out / "spec.json")
    (out / "reference.json").write_text(json.dumps(dict(nets=nets, routing_mm=round(cost(human, nets), 1), score=score(human, d0, s), terms=clean.terms(human, refs), ideal_mm=round(clean.ideal(human, refs), 1))))
    t = Tools(out / "board", s)
    t.known = d0   # errors the designer's board already has are not held against a move
    t.call("rip_up_nets", {"nets": nets})
    bare = pcb.read_text()
    with t._scratch() as lifted:
        lifted.write(t.board.without({c.span: c for r in refs for c in t.board.local_zone_copper(r)}.values()))
        at = Place(lifted.board)
    for seed in range(40):
        if not (change := scatter(t, at, ics, small, random.Random(f"{name} {seed}"))):
            print("   seed", seed, "does not fit", flush=True)
            continue
        try:
            t._poses([(r, *change[r], SNAP_MM) for r in refs], route=False)
            began = time.monotonic()
            route(t, nets)
            if not (new := errors(d := drc(pcb)) - errors(d0)):
                break
            why = f"new errors {dict(new)}"
        except Rejected as e:
            why = str(e)[:120]
        print("   seed", seed, why, flush=True)
        pcb.write_text(bare)
        t.reload()
    else:
        raise SystemExit(f"{name}: no legal start found")
    print(f"{name}: seed {seed}, {len(refs)} parts, {len(nets)} nets, bbox {bbox}, routed and checked in {time.monotonic() - began:.0f} s\n"
          f"   start score {score(t.board, d, s, d0)}, open {sorted(open_nets(d))}, {clean.terms(t.board, refs)}, ideal {clean.ideal(t.board, refs):.0f} mm\n"
          f"   designer    {score(human, d0, s)}, {clean.terms(human, refs)}, ideal {clean.ideal(human, refs):.0f} mm", flush=True)


if __name__ == "__main__":
    for task in sys.argv[1:] or BLOCKS:
        build(task)
