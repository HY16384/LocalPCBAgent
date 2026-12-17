"""Build the local tasks: one functional block each, finished but mediocre, with the rest of the board locked.

Each task removes the block's signal routing from a copy of the board, puts its parts in worse places, and routes the block once with
default settings. `far`: parts pushed 2.5 mm or more away. `near`: pushed away, then put back by the Mover's rule, so that rule has
nothing left to gain. A routing task leaves the parts alone. reference.json holds the designer's cost for the same nets. Only the report reads it: the original
placement is not necessarily good, so it is a yardstick, not a goal.    m2_tasks.py [TASK...]
"""
import json, math, random, re, shutil, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pcb_agent.board import Board, ideal_length, pair_partner
from pcb_agent.evaluate import VIA_COST_MM, drc, errors, open_nets, score
from pcb_agent.policies import places
from pcb_agent.project import board_file, copy_project
from pcb_agent.spec import Classes, DiffPair, NetWidth, Spec
from pcb_agent.tools import Rejected, Tools

# Every net of a task gets a decision: a width rule, or none. The spec's power-net test also catches these: signals drawn wide, or named after a supply.
SIGNALS = {"Net-(U5-SPI_I2C_N)", "Net-(U5-SYNC)", "/MISO_1V8", "/MOSI_1V8", "/NCS_1V8", "/I2C_1V8_SCL", "/I2C_1V8_SDA"}
LIGHT = {"+1V8": .2}   # a sensor's supply: the designer's 0.5 mm with short necks would force the designer's placement
u = lambda ref, *names: [f"Net-({ref}-{n})" for n in names]
TASKS = {   # name: (board, how it starts, goal, nets)
    "tof-sensor": ("tof", "unrouted", "Route the time-of-flight sensor U1 to its level shifter U2 and its pull-up resistors, with short direct traces.",
                   ["/INT", "/LPN", "/MCLK", "/MISO_1V8", "/MOSI_1V8", "/NCS_1V8", "/SPI_I2C_N", "/SYNC"]),
    "tof-shifter": ("tof", "autorouted", "Shorten the SPI bus on both sides of the level shifter U2, and use few vias.",
                    ["/SPI_MISO", "/SPI_MOSI", "/SPI_SCK", "/TOF_CS", "/MISO_1V8", "/MOSI_1V8", "/NCS_1V8", "/MCLK"]),
    "charger-buck": ("battery-charger", "unrouted", "Route the battery charger U1: keep the switch node and the PMID loop short and wide, then connect the setting resistors.",
                     ["/PMID", "/SW", "/SNS", *u("U1", "BTST", "CBSET", "ILIM", "MID", "REGN", "TS")]),
    "charger-boost": ("battery-charger", "autorouted", "Tidy the feedback, enable, mode and bias connections around the converter U3. The feedback net should be as short as possible.",
                      u("U3", "BST", "EN", "FB", "MODE", "VCC")),
    "interface-tof": ("interface", "unrouted", "Route the time-of-flight sensor U5 to its level shifter U8 and its pull-up resistors, with short direct traces.",
                      u("U5", "INT", "LPn", "MISO", "NCS", "SCL{slash}MCLK", "SDA{slash}MOSI", "SPI_I2C_N", "SYNC")),
    "interface-flow": ("interface", "autorouted", "Tidy the optical flow sensor U3: short supply decoupling on /2V and VREG, and a direct chip select.",
                       ["/2V", "/FLOW_CS", *u("U3", "LED_N", "NRESET", "VREG")]),
    "camera-i2c": ("vl53l9cx", "unrouted", "Route both sides of the I2C level shifter U3 to the sensor, its pull-ups and the connectors.",
                   ["/I2C_1V8_SCL", "/I2C_1V8_SDA", "/I2C_3V3_SCL", "/I2C_3V3_SDA", "Net-(U3-EN)"]),
    "camera-control": ("vl53l9cx", "autorouted", "Shorten the sensor's clock, reset and sync lines and its 1.2 V supply, and use few vias.",
                       ["/AP_CLK", "/INTR", "/SYNC_IN", "/XSHUT", "/CAM_GPIO", "+1V2"]),
    "fpga-adc": ("fpga", "unrouted", "Route the battery monitor ADC U53: short filtered analog inputs and references first, then the thermistor and SPI lines.",
                 [*("/gate_adc/" + n for n in ("AVDD_ADC", "DECAP", "IBAT_F", "VBAT_DIV")), "NTC1", "NTC2", "NTC3", "NTC4", "SLOW_CS", "SLOW_SDI", "SLOW_SDO"]),
    "fpga-buck": ("fpga", "autorouted", "Tidy the 1.2 V converter U2: a short wide switch node, and a feedback net kept as short as possible.",
                  [*("/supply/" + n for n in ("MODE_1V2", "SS_1V2", "SW_1V2")), "EN_1V2", "FB_1V2"]),
    # held out: built once the design was frozen, and never tuned on
    "hdmi-tmds": ("hdmi-adapter", "unrouted", "Route the HDMI adapter: the four TMDS pairs coupled and length-matched, then the control lines, with short traces and few vias.",
                  ["TMDS_D2_P", "TMDS_D2_N", "TMDS_D1_P", "TMDS_D1_N", "TMDS_D0_P", "TMDS_D0_N", "TMDS_CLK_P", "TMDS_CLK_N", "HPD", "CEC", "SCL", "SDA", "+5V"]),
}
CHARGER = ("battery-charger", ["L1", "C2", "C3", "C4", "C5", "C6", "C7", "R3", "R4", "R5", "R6", "R7"],
           "Improve the battery charger U1's block: its inductor, capacitors and setting resistors belong close to it, with the switch node, PMID and SNS "
           "connections as short as possible.", TASKS["charger-buck"][3] + ["/CHG_BAT", "/CHG_MID"])
INTERFACE = ("interface", ["R14", "R15", "R16", "R19"], "Improve the sensor U5's block: the pull-up resistors belong close to U5 and its level shifter U8, with short traces.",
             TASKS["interface-tof"][3] + ["+1V8"])
CAMERA = ("vl53l9cx", ["C2", "C10", "R6"], "Improve the camera block: the 1.2 V capacitors belong close to the regulator U2 and the sensor U1, and the clock resistor R6 close to "
          "the oscillator Y1, with short traces.", TASKS["camera-control"][3] + ["Net-(Y1-OUT)"])
GATE = ("power", ["C110", "R102", "R130", "R131"], "Improve the motor 1 gate driver U101's block: its bootstrap capacitor, dead-time resistor and the "
        "high-side gate resistors of Q103 belong close to their pins, with short traces.", ["/Motor 1/BSTA", "/Motor 1/DT", "/Motor 1/GHC", "Net-(Q103-HSG)"])   # most of this board's copper is locked
HAT = ("hat", ["C104", "C105", "C106", "C110", "R106", "R107", "R108", "R109"], "Improve the charger U101's block: its PMID, bootstrap and REGN capacitors and its "
       "setting resistors belong close to U101, with PMID as short as possible.", ["/Power/PMID", "/Power/TS", "Net-(U101-BTST)", "Net-(U101-ILIM)", "Net-(U101-REGN)", "Net-(U101-TS_BIAS)"])
RP = ("RP2350_80QFN_minimal", ["C3", "C4", "C9", "R2", "R3", "R7", "R8"], "Improve the RP2350 U1's block: the crystal parts close to Y1 and U1, the USB resistors "
      "close to U1 with the pairs coupled, and the VREG_AVDD filter close to its pin.", ["/USB_D+", "/USB_D-", "/VREG_AVDD", "/XIN", "/XOUT", "Net-(C4-Pad1)", "Net-(U1-USB_DM)", "Net-(U1-USB_DP)"])
BUCK = ("acoustic-array", ["C201", "C202", "C206", "R201", "R203", "R204"], "Improve the 1.2 V converter U2's block: its input capacitors close to U2's supply pins, "
        "the feedback divider close to FB with the feedback net as short as possible, then the enable and power-good lines.", ["/ARRAY_EN", "/PG_1V2", "Net-(U2-FB)", "Net-(U2-SW)", "PI_5V"])
BOOST = ("hat", ["C111", "C114", "C115", "R110", "R111", "R112"], "Improve the boost converter U102's block: its bootstrap, VCC and compensation parts and "
         "its feedback divider belong close to U102, with the feedback net as short as possible.", ["Net-(C115-Pad1)", "Net-(U102-BST)", "Net-(U102-COMP)", "Net-(U102-FB)", "Net-(U102-VCC)"])
HELD = {"hat-charger-far": (HAT, "far"), "hat-boost-far": (BOOST, "far"), "power-gate-far": (GATE, "far"), "hat-charger-near": (HAT, "near"), "rp2350-clock-near": (RP, "near"), "acoustic-buck-far": (BUCK, "far"), "acoustic-buck-near": (BUCK, "near")}
PLACE = {**HELD, "camera-far": (CAMERA, "far"), "interface-far": (INTERFACE, "far"), "interface-near": (INTERFACE, "near"), "charger-near": (CHARGER, "near")}
DEFAULT = [*(k for k in PLACE if k not in HELD), "camera-control"]   # the benchmark. tof-sensor has a net KRT never manages, and on fpga-adc no edit of Scripted helped


def cost(b, nets):
    return sum(b.length(n) + VIA_COST_MM * b.vias(n) for n in nets)


def push_away(t, refs, rng):
    """Shift each part at least 2.5 mm to a legal spot, with its zone pads reconnected and its signal nets left unrouted."""
    zones = t.board.zone_nets
    for ref in refs:
        at = t.board.poses[ref][:2]
        for i in range(60):   # crowded parts may need to go further
            a, r = rng.uniform(0, 2 * math.pi), rng.uniform(2.5, 4.5 + max(0, i - 20) / 10)
            try:
                before = t.pcb.read_text()
                got = t.call("move_component", {"ref": ref, "dx": round(r * math.cos(a), 1), "dy": round(r * math.sin(a), 1), "route": False})
            except Rejected:
                continue
            home = math.dist(t.board.poses[ref][:2], at)
            if not set(got["maybe_open"]) & zones and home >= 2.5:
                print(f"   {ref} moved {home:.1f} mm", flush=True)
                break
            t.pcb.write_text(before)
            t.reload()
        else:
            print(f"   {ref} stays: no legal spot found", flush=True)


def route(t, nets):
    """The whole block at once, short nets first. If one net spoils the batch, set that one aside and route it alone at the end."""
    todo, alone = sorted(nets, key=lambda n: ideal_length(t.board.pads[n])), []
    while todo:
        try:
            t.call("reroute_nets", {"nets": todo})
            break
        except Rejected as e:
            bad = next((n for n in sorted(todo, key=len, reverse=True) if n in str(e)), todo[-1])
            print("   aside:", bad, str(e)[:110], flush=True)
            todo.remove(bad)
            alone.append(bad)
    for n in alone:
        try:
            t.call("reroute_net", {"net": n})
        except Rejected as e:
            print("   left open:", n, str(e)[:110], flush=True)


def build(name):
    if name in TASKS:
        (board, _, goal, nets), pushed, how = TASKS[name], [], "routing"
    else:
        (board, pushed, goal, nets), how = PLACE[name]
    src, out = next(p for p in (ROOT / "runs/heldout" / board, ROOT / "runs/m0/src" / board) if p.exists()), ROOT / "runs/m2/tasks" / name
    shutil.rmtree(out, ignore_errors=True)
    pushed = list(pushed)
    b, classes = Board(board_file(src)), Classes(board_file(src))
    pts = [(p.x, p.y) for n in nets for p in b.pads[n]] + [q for c in b.copper if c.net in nets for q in c.points]
    bbox = [round(f(v[i] for v in pts) + d, 1) for f, d in ((min, -8 if pushed else -3), (max, 8 if pushed else 3)) for i in (0, 1)]
    mine = set(nets)
    refs = sorted(r for r in b.poses if re.fullmatch(r"(R|C|L|FB)\d+", r or "") and (s := {n for n in b.nets_of(r) - b.zone_nets if len(b.pads[n]) > 1}) and s <= mine)
    rules, pairs = [], []
    for n in sorted(mine):   # the designer's pairs set the rule: their width and gap, with room for their uncoupled length and skew
        if (m := pair_partner(n, b.pads)) in mine and n < m:
            r = DiffPair(n, m, 0, 0, 0, 0)
            r.width_mm, r.gap_mm = r.uncoupled(b, n)[1]   # what the designer used most, then how much of each side misses it
            r.max_uncoupled_mm, r.max_skew_mm = math.ceil(max(r.uncoupled(b, x)[0] for x in r.nets) + 2), math.ceil(10 * r.skew(b) + 1) / 10
            r.gap_mm = max(r.gap_mm, max(classes.clearance(x) for x in r.nets))
            pairs.append(dict(net_p=n, net_n=m, width_mm=r.width_mm, gap_mm=r.gap_mm, max_skew_mm=r.max_skew_mm, max_uncoupled_mm=r.max_uncoupled_mm))
    paired = {n for r in pairs for n in (r["net_p"], r["net_n"])}
    for n in Spec(no_width_rule=[], diff_pair=[DiffPair(**r) for r in pairs]).undecided(b, classes):
        if n in mine - SIGNALS:   # the designer's own widths become the rule
            w = b.widths(n)[1]
            neck = min(c.size for c in b.copper if c.net == n and c.kind != "via")
            neck = math.floor(100 * min([neck] + [min(p.w, p.h) for p in b.pads[n]])) / 100   # a track may be as narrow as the pin it enters
            neck = max(neck, classes.board_min)
            if n in LIGHT:
                w = neck = LIGHT[n]
            necks = [v[0] for v in NetWidth([n], w, neck, 0).violations(b, n)]
            rules.append(dict(nets=[n], min_width_mm=w, neck_width_mm=neck, max_neck_mm=math.ceil(max(necks, default=0) + 2)))
    human = round(sum(b.length(n) + VIA_COST_MM * b.vias(n) for n in nets), 1)
    spec = dict(version=1, goal=goal, scope=dict(allowed_refs=refs, allowed_nets=nets, allowed_bbox=bbox), hard_constraints=dict(net_width=rules, diff_pair=pairs, no_width_rule=sorted(mine - {n for r in rules for n in r["nets"]} - b.zone_nets - paired)))
    pcb = copy_project(src, out / "board")
    (out / "spec.json").write_text(json.dumps(spec, indent=1))
    (out / "reference.json").write_text(json.dumps(dict(nets=nets, designer_mm=human)))
    (out / "limits").write_text("--seconds 300 --max-edits 3")
    s = Spec.load(out / "spec.json")
    unmet = s.violations(b)
    t = Tools(out / "board", s)
    t.call("rip_up_nets", {"nets": nets})
    if pushed:   # slow on crowded boards, so the result is kept
        saved = ROOT / "runs/m2/pushed" / (name.rsplit("-", 1)[0] if name in HELD else board)   # held-out boards have two blocks
        if saved.exists():
            t.pcb.write_text(board_file(saved).read_text())
            t.reload()
        else:
            push_away(t, pushed, random.Random(0))
            copy_project(out / "board", saved)
    if how == "near":
        for ref, pad in list(places(t.describe_parts())):
            if ref in pushed:
                try:
                    print("  ", ref, "next to", pad, t.call("place_near", {"ref": ref, "pad": pad, "route": False})["now_at"], flush=True)
                except Rejected as e:
                    print("  ", ref, "stays:", str(e)[:100], flush=True)
    route(t, [n for n in nets if n not in t.board.zone_nets])
    d = drc(pcb)
    was = score(t.board, d, s)
    for n in sorted(open_nets(d) & mine - t.board.zone_nets):   # one more try each, kept only if it helps
        before = t.pcb.read_text()
        try:
            t.call("reroute_net", {"net": n, "via_cost": 3})
        except Rejected:
            continue
        now = drc(pcb)
        if score(t.board, now, s) < was:
            d, was = now, score(t.board, now, s)
        else:
            t.pcb.write_text(before)
            t.reload()
    fresh = lambda d: errors(d) - errors(drc(board_file(src)))
    for n in sorted(mine - t.board.zone_nets):   # a start may be incomplete, but never adds errors: what still collides is left open
        if fresh(d) and any(f"[{n}]" in i["description"] for v in d["violations"] if v["severity"] == "error" for i in v["items"]):
            t.call("rip_up_nets", {"nets": [n]})
            d = drc(pcb)
            print("   ripped up because of errors:", n, "leaves", dict(fresh(d)), flush=True)
    print(f"{name:15} {how:8} nets {len(nets):2} parts {len(refs):2} bbox {bbox} designer {human} starts at "
          f"{cost(Board(pcb), nets):.1f} score {score(Board(pcb), d, s)} open {sorted(open_nets(d) & mine)}; pairs {[(r['net_p'], r['width_mm'], r['gap_mm'], r['max_skew_mm'], r['max_uncoupled_mm']) for r in pairs]}; rules {[(r['nets'][0], r['min_width_mm'], r['neck_width_mm'], r['max_neck_mm']) for r in rules]}; "
          f"designer's board breaks {[v[1] for v in unmet]}; original errors {sum(errors(drc(board_file(src))).values())}", flush=True)


if __name__ == "__main__":
    for task in sys.argv[1:] or DEFAULT:
        build(task)
