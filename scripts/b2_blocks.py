"""Build the Step B tasks: one block each where the ICs may move too, on the development boards.

The start is a scattered placement, routed once with default settings: connections may be open, but it adds no rule errors. The fixed parts, and all copper of nets outside the block, stay.
Every spec sets "cleanliness". reference.json holds the designer's score terms for the report only: a yardstick, not a goal.
A block only becomes a task if the router can finish the designer's own placement: `check` rips up the block's nets there and routes them again.
    b2_blocks.py [TASK...]          build the development tasks, or the named ones; held-out tasks go to runs/c4/tasks
    b2_blocks.py check TASK...
"""
import json, math, random, shutil, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from m2_tasks import cost, route
from m2_vision import Place
from pcb_agent import clean
from pcb_agent.board import Board, outline
from pcb_agent.evaluate import drc, errors, open_nets, problems, score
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

# Held out (C4): boards never tuned on. The engine was frozen at e825b70 before these were cut.
# Failed `check`, so not used: the RP2350's flash U3 (+3V3 open), the hat's camera regulator U303 with Y301 (hole clearance) and its USB-C controller
# U1 with Q1 (I2C across the whole board stays open). hdmi-adapter has no part to move, and most copper of power is locked.
HELD = {
    "acoustic-power": ("acoustic-array", ["U2", "U3", "U4"], ["L201", "C201", "C202", "C206", "C207", "C208", "C210", "C211", "R201", "R202", "R203", "R204"],
                       [width(["+1V2", "+3V3"], .2, .127, 4), width(["PI_5V"], .3, .2, 3)], "Place and route the converter U2 and the regulators U3 and U4 with their inductor, capacitors and resistors: short direct traces, few vias, tidy rows."),
    "hat-buck": ("hat", ["U302"], ["L302", "C304", "C305", "C306", "R304", "R305", "R306"],
                 [width(["LEP_1V2"], .4, .2, 3), width(["Net-(U302-SW)"], .5, .3, 2)], "Place and route the 1.2 V converter U302 with its inductor, capacitors and divider: short direct traces, few vias, tidy rows."),
    "rp2350-clock": ("RP2350_80QFN_minimal", ["Y1"], ["C3", "C4", "R2"],
                     [], "Place and route the crystal Y1 with its load capacitors and series resistor: short direct traces, few vias, tidy rows."),
}
# The same start board under another spec: allowed_bbox grown by mm on each side, place_bbox the old box or not, and which pin each capacitor serves.
# -wide was made after the first C4 run: there KRT took +1V2, which also feeds the FPGA, 3.5 mm outside acoustic-power's box, and all 4 of search's
# layouts were refused for it. -c5 came after the second, where parts wandered in the wider box and U4's capacitors ended beside a microphone.
# So acoustic-array counts as a development board from here on.
VARIANTS = {
    "acoustic-power-wide": ("acoustic-power", 5, False, {}),
    "acoustic-power-c5": ("acoustic-power", 5, True, {"C201": "U2.1", "C202": "U2.3", "C206": "U3.1", "C207": "U3.5", "C208": "U3.5", "C210": "U4.5", "C211": "U4.5"}),
}


def variant(name):
    base, mm, fence, owners = VARIANTS[name]
    out = ROOT / "runs/c4/tasks" / name
    shutil.rmtree(out, ignore_errors=True)
    shutil.copytree(out.with_name(base), out)
    spec = json.loads((out / "spec.json").read_text())
    box = spec["scope"]["allowed_bbox"]
    spec["scope"]["allowed_bbox"] = [round(v + d * mm, 1) for v, d in zip(box, (-1, -1, 1, 1))]
    if fence:
        spec["scope"]["place_bbox"] = box
    if owners:
        spec["decouple"] = owners
    (out / "spec.json").write_text(json.dumps(spec, indent=1))
    s, human = Spec.load(out / "spec.json"), Board(board_file(ROOT / "runs/heldout" / HELD[base][0]))
    Tools(out / "board", s)   # checks the spec against the board
    ref = json.loads((out / "reference.json").read_text())
    refs = s.scope.allowed_refs
    ref.update(score=score(human, drc(board_file(ROOT / "runs/heldout" / HELD[base][0])), s), terms=clean.terms(human, refs, s.decouple))
    (out / "reference.json").write_text(json.dumps(ref))
    print(f"{name}: {spec['scope']['allowed_bbox']}, parts in {spec['scope'].get('place_bbox')}\n   designer {ref['score']} {ref['terms']}\n"
          f"   start {clean.terms(Board(board_file(out / 'board')), refs, s.decouple)}")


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


def setup(name, out):
    """The designer's board in out/board with the block's own nets ripped up, spec.json and reference.json beside it."""
    board, ics, small, rules, goal = {**BLOCKS, **HELD}[name]
    src, refs = ROOT / ("runs/heldout" if name in HELD else "runs/m0/src") / board, [*ics, *small]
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
    return ics, small, refs, nets, bbox, human, d0, pcb, s, t


def check(name):
    out = ROOT / "runs/c4/check" / name
    *_, refs, nets, _, human, d0, pcb, s, t = setup(name, out)
    began = time.monotonic()
    try:
        route(t, nets)
    except Rejected as e:
        print(f"{name}: refused {e}", flush=True)
    d = drc(pcb)
    print(f"{name}: {len(refs)} parts, {len(nets)} nets, {time.monotonic() - began:.0f} s\n   KRT      {score(t.board, d, s, d0)}, block {cost(t.board, nets):.0f} mm\n"
          f"   designer {score(human, d0, s)}, block {cost(human, nets):.0f} mm\n   " + "\n   ".join(problems(d, d0)), flush=True)


def build(name):
    out = (ROOT / "runs/c4/tasks" if name in HELD else OUT) / name
    ics, small, refs, nets, bbox, human, d0, pcb, s, t = setup(name, out)
    bare = pcb.read_text()
    with t._scratch() as lifted:
        lifted.write(t.board.without(t.board.local_zone_copper(*refs)))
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
    checking = sys.argv[1:2] == ["check"]
    for task in sys.argv[1 + checking:] or BLOCKS:
        (check if checking else variant if task in VARIANTS else build)(task)
