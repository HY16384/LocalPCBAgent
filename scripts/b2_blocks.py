"""Build the Step B tasks: one block each where the ICs may move too, on the development boards.

The start is a scattered placement, routed once with default settings: connections may be open, but it adds no rule errors. The fixed parts, and all copper of nets outside the block, stay.
Every spec sets "cleanliness". reference.json holds the designer's score terms for the report only: a yardstick, not a goal.
A block only becomes a task if the router can finish the designer's own placement: `check` rips up the block's nets there and routes them again.
    b2_blocks.py [TASK...]          build the development tasks, or the named ones; held-out tasks go to runs/c4/tasks, those of Phase 2 and of Phase 3's step 4 to runs/p2/tasks
    b2_blocks.py check TASK...
"""
import json, math, random, re, shutil, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from m2_tasks import cost, route
from m2_vision import Place
from pcb_agent import clean
from pcb_agent.board import Board, kids, sexpr, top_blocks, val
from pcb_agent.evaluate import drc, errors, open_nets, problems, score
from pcb_agent.manager import to_edge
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


def courtyards(text, mm=.25):
    """The board with a courtyard for every footprint that has none: the box around its pads plus mm. The engine needs one for each part."""
    for s, e in reversed([*top_blocks(text)]):
        if not text.startswith("(footprint", s) or ".CrtYd" in text[s:e] or not (pads := kids(f := sexpr(text[s:e]), "pad")):
            continue
        turn, pts = float((*val(f, "at"), 0, 0)[2]), []
        for p in pads:
            (x, y, a), (w, h) = map(float, (*val(p, "at"), 0)[:3]), map(float, val(p, "size"))
            c, n = abs(math.cos(math.radians(a - turn))), abs(math.sin(math.radians(a - turn)))   # a pad's angle counts from the board, its place from the part
            pts += [(x + k * (w * c + h * n) / 2, y + k * (w * n + h * c) / 2) for k in (-1, 1)]
        (x0, x1), (y0, y1) = ((min(v) - mm, max(v) + mm) for v in zip(*pts))
        box = f'(fp_rect (start {x0:.3f} {y0:.3f}) (end {x1:.3f} {y1:.3f}) (stroke (width 0.05) (type solid)) (fill no) (layer "{val(f, "layer")[0][0]}.CrtYd"))'
        text = text[:e - 1] + box + text[e - 1:]
    return text


def no_teardrops(text):
    """The board without teardrops: KiCad keeps them as zones, and what is left of them after a rip-up confuses the router."""
    for s, e in reversed([*top_blocks(text)]):
        if text.startswith("(zone", s) and re.search(r"\(attr\s*\(teardrop", text[s:e]):
            text = text[:s] + text[e:]
    return text


# Phase 2: boards never tuned on, from KiCad's own demos: (folder there, net class changes, severities). The engine was frozen at 9ba73c5 before their starts were cut.
# Seeds: D10 is one, because without it the facts stop at the switch node and list the converter's output capacitor nowhere. R15 and R16 stay with the trimpot RV1.
DEMOS = Path("/usr/share/kicad/demos")
FRESH_BOARDS = {
    "coldfire": ("kit-dev-coldfire-xilinx_5213/kit-dev-coldfire-xilinx_5213", {}, {}),
    "programmer": ("pic_programmer/pic_programmer", {}, dict(silk_overlap="warning", silk_over_copper="warning")),   # KiCad's own default; as errors they refuse any part beside a label
    "mixer": ("multichannel/multichannel_mixer", dict(track_width=.3, clearance=.3, via_diameter=1.5, via_drill=.8), {}),   # its class is below the board's own minimums
    # Phase 3, step 4. Their designers did not follow these rules themselves
    "openair-max": ("openair-max/One-Air-Max", {}, {}),
    "feather": ("royalblue54L_feather/RoyalBlue54L-Feather", dict(track_width=.15, clearance=.1, via_diameter=.45, via_drill=.2), {}),
}
MINIMUMS = {"openair-max": dict(min_track_width=.15, min_through_hole_diameter=.3)}   # there is no minimum track, and the smallest hole is larger than the board's own vias
REDRAW = {"openair-max": courtyards, "feather": no_teardrops}
FRESH = {
    "cold-uart": ("coldfire", ["U202", "U203"], ["C203", "C204", "C205", "C206", "C207", "R205", "C208", "C209", "C210", "C211", "C214", "R208"],
                  [], "Place and route the RS-232 transceivers U202 and U203 with their charge-pump and supply capacitors and pull-downs: short direct traces, few vias, tidy rows."),
    "pic-boost": ("programmer", ["U4", "D10"], ["L1", "C3", "C4", "C5", "R10"],
                  [width(["Net-(D10-A)", "VPP"], .5, .4, 2), width(["VCC"], .8, .5, 3)], "Place and route the boost converter U4 with its diode, inductor, output capacitor and compensation: short direct traces, few vias, tidy rows."),
    "mixer-ref": ("mixer", ["IC1"], ["C3", "R1", "R2", "R3"],
                  [width(["+12V"], .5, .3, 3)], "Place and route the dual op-amp IC1 with its supply capacitor, divider and feedback resistor: short direct traces, few vias, tidy rows."),
    "protector": ("openair-max", ["U4"], ["R9", "C16", "R12", "C18", "R15", "C21", "R14", "C20", "C22", "R51", "R23", "R27", "R22", "C17", "R24"],
                  [], "Place and route the battery protector U4 with its cell filters, supply capacitors and strap resistors: short direct traces, few vias, tidy rows."),
    "nrf-core": ("feather", ["Y2"], ["C18", "C20", "C10", "C15", "C16", "C17", "C19", "C21", "C22", "C23", "C7", "R8"], [width(["/Debugger/nRF52_VDD"], .25, .15, 3)],
                 "Place and route the crystal Y2 with its load capacitors and the supply and regulator capacitors of the microcontroller U5: short direct traces, few vias, tidy rows."),
}
STAYS = {"nrf-core": ["U5"]}   # ICs the block is built around that do not move
# The rest of the rubric: what each capacitor serves, nets kept apart, likely pairs that are none, and how many mm the nets may go around the block (4 if not given). C205, C206, C210 and C211 join two pins of one chip, which no owner can say.
RUBRIC = {
    "cold-uart": dict(decouple={"C203": "U202.16", "C204": "U202.2", "C207": "U202.6", "C208": "U203.16", "C209": "U203.2", "C214": "U203.6"}),
    "pic-boost": dict(decouple={"C3": "D10.1", "C4": "U4.1"}, apart=[("Net-(D10-A)", "Net-(U4-FB+)", 1), ("Net-(D10-A)", "Net-(U4-Vc)", 1)]),
    "mixer-ref": dict(decouple={"C3": "IC1.8"}, apart=[("Net-(IC1B-IN+)", "/CH1/OUT", .5)]),
    "protector": dict(decouple={"C20": "U4.1", "C22": "U4.2"}, no_pair_rule=["/Battery_holder/SRN", "/Battery_holder/SRP"], reach=8),   # current sense; the filter capacitors have no owner
    "nrf-core": dict(decouple={"C18": "Y2.1", "C20": "Y2.3", "C10": "U5.8", "C15": "U5.40", "C16": "U5.30", "C17": "U5.18", "C19": "U5.1", "C21": "U5.27", "C22": "U5.26", "C23": "U5.11", "C7": "U5.10"}),
}
# The same start board under another spec: allowed_bbox grown by mm on each side, place_bbox the old box or not, and which pin each capacitor serves.
# -wide was made after the first C4 run: there KRT took +1V2, which also feeds the FPGA, 3.5 mm outside acoustic-power's box, and all 4 of search's
# layouts were refused for it. -c5 came after the second, where parts wandered in the wider box and U4's capacitors ended beside a microphone.
# So acoustic-array counts as a development board from here on.
VARIANTS = {
    "acoustic-power-wide": ("acoustic-power", 5, False, {}),
    "acoustic-power-c5": ("acoustic-power", 5, True, {"C201": "U2.1", "C202": "U2.1", "C206": "U3.1", "C207": "U3.5", "C208": "U3.5", "C210": "U4.5", "C211": "U4.5"}),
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


def source(name):
    """The folder of the designer's board. A demo is copied first: only its own files, because a second board beside it (mixer) is refused."""
    board = {**BLOCKS, **HELD, **FRESH}[name][0]
    if name not in FRESH:
        return ROOT / ("runs/heldout" if name in HELD else "runs/m0/src") / board
    src, (demo, changes, severities) = ROOT / "runs/p2/src" / board, FRESH_BOARDS[board]
    if not src.exists():
        new, at = src.with_name(f"{board}.new"), (DEMOS / demo).parent   # renamed when it is whole
        shutil.rmtree(new, ignore_errors=True)
        new.mkdir(parents=True)
        for p in [*at.iterdir(), *at.glob("sch/*.kicad_sch")]:   # the feather keeps its sheets in sch; the facts read them only beside the board
            if p.suffix == ".kicad_sch" or p.stem == Path(demo).name and p.suffix.startswith(".kicad") or p.name.endswith("-lib-table"):
                shutil.copy2(p, new / p.name)
        pro, pcb = (new / f"{Path(demo).name}.kicad_{x}" for x in ("pro", "pcb"))
        rules = json.loads(pro.read_text())
        rules["net_settings"]["classes"][0].update(changes)
        rules["board"]["design_settings"]["rule_severities"].update(severities)
        rules["board"]["design_settings"]["rules"].update(MINIMUMS.get(board, {}))
        pro.write_text(json.dumps(rules, indent=2))
        if board in REDRAW:
            pcb.write_text(REDRAW[board](pcb.read_text()))
        new.rename(src)
    return src


def setup(name, out):
    """The designer's board in out/board with the block's own nets ripped up, spec.json and reference.json beside it."""
    _, ics, small, rules, goal = {**BLOCKS, **HELD, **FRESH}[name]
    src, refs, more = source(name), [*ics, *small], RUBRIC.get(name, {})
    shutil.rmtree(out, ignore_errors=True)
    human, d0 = Board(board_file(src)), drc(board_file(src))
    nets = sorted({n for r in refs for n in human.nets_of(r) if len(human.pads[n]) > 1} - human.zone_nets)
    pts = [(p.x, p.y) for n in nets for p in human.pads[n]] + [p[3:5] for p in (human.yards[r] for r in refs)]
    reach = more.get("reach", 4)
    bbox = to_edge(human, [round(f(v[i] for v in pts) + d, 1) for f, d in ((min, -reach), (max, reach)) for i in (0, 1)])
    ruled = {n for r in rules for n in r["nets"]}
    spec = dict(version=1, goal=goal, cleanliness=True, scope=dict(allowed_refs=refs, allowed_nets=nets, allowed_bbox=bbox),
                hard_constraints=dict(net_width=rules, no_width_rule=sorted(set(nets) - ruled), no_pair_rule=more.get("no_pair_rule", []), apart=[dict(a=a, b=b, mm=mm) for a, b, mm in more.get("apart", ())]),
                decouple=more.get("decouple", {}))
    pcb = copy_project(src, out / "board")
    (out / "spec.json").write_text(json.dumps(spec, indent=1))
    s = Spec.load(out / "spec.json")
    if name in FRESH and (broken := s.violations(human)):
        raise SystemExit(f"{name}: the designer's own board breaks the rubric: {broken}")
    (out / "reference.json").write_text(json.dumps(dict(nets=nets, routing_mm=round(cost(human, nets), 1), score=score(human, d0, s), terms=clean.terms(human, refs, s.decouple), ideal_mm=round(clean.ideal(human, refs), 1))))
    t = Tools(out / "board", s)
    t.known = d0   # errors the designer's board already has are not held against a move
    t.call("rip_up_nets", {"nets": nets})
    return ics, small, refs, nets, bbox, human, d0, pcb, s, t


def check(name):
    out = ROOT / ("runs/p2/check" if name in FRESH else "runs/c4/check") / name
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
    out = (ROOT / "runs/p2/tasks" if name in FRESH else ROOT / "runs/c4/tasks" if name in HELD else OUT) / name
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
