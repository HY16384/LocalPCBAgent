"""Layer 1: writes the spec for one block. Code extracts the facts and derives nets and boxes; a frontier model, or rule() as the baseline
without one, only makes the judgment calls: which parts belong to the block, what each capacitor serves, widths, pairs, nets kept apart, routing order.

Neither may see where a part that could move stands now, because on a finished board that is the designer's answer: facts() gives positions
of fixed parts only. Every request stands alone, with no history.
"""
import base64
import collections
import fcntl
import json
import math
import os
import re
import subprocess
import tempfile
import threading
from pathlib import Path

from .board import RAIL_PADS, Board, kids, outline, reference, sexpr, val
from .project import board_file, project_files
from .spec import MOVABLE, Classes, Scope, Spec
from .tools import Rejected, check_args

MODEL, EFFORT, TIMEOUT_S, TRIES = "claude-opus-5-6", "medium", 600, 4   # TRIES: the first answer and up to 3 corrected ones
PLACE_MM, ROUTE_MM, RAIL_MM = 2, 4, 5   # room around the parts, around the parts and the nets' pads, and more for a rail: C4's +1V2 went 3.5 mm outside a box without it
SHOWN = 24   # pads listed per net

# --- facts ---


def _schematic(folder):
    """{ref: [(sheet, x, y)]} of every symbol drawn in the project; empty without schematics."""
    at = collections.defaultdict(list)
    for f in project_files(folder):
        if f.suffix == ".kicad_sch":
            for s in kids(sexpr(f.read_text()), "symbol"):
                if (r := reference(s)) and val(s, "at"):
                    at[r].append((f.name, *map(float, val(s, "at")[:2])))
    return at


def facts(folder, seeds, stay=(), parts=()):
    """What the board says about the block around the ICs in `seeds`, as plain data without the position of any part that may move.
    The ICs in `stay` belong to the block too but do not move: small parts that serve them may join, and their pins are listed.
    `parts`: the block is the seeds and exactly these; without it the model chooses."""
    pcb = board_file(folder)
    b, classes, drawn = Board(pcb), Classes(pcb), _schematic(folder)
    pads = collections.defaultdict(list)
    for p in (p for ps in b.pads.values() for p in ps):
        pads[p.ref].append(p)
    if bad := [s for s in seeds if s not in pads or s in b.locked] + [s for s in stay if s not in pads]:
        raise ValueError(f"seeds that are not on the board or are locked: {bad}")
    ground = max(b.pads, key=lambda n: len(b.pads[n]))
    nets_of = lambda r: {p.net for p in pads[r]} - {ground}
    small = {r for r in pads if MOVABLE.fullmatch(r) and len(pads[r]) == 2 and r not in b.locked and r not in seeds}
    near = set().union(*map(nets_of, [*seeds, *stay]))
    first = {r for r in small if nets_of(r) & near}
    near |= {n for r in first for n in nets_of(r) if len(b.pads[n]) <= RAIL_PADS or r[0] in "LF"}   # one signal further, such as the far half of a divider, or the rail a converter makes behind its inductor
    movable = [*seeds, *sorted(first | {r for r in small if nets_of(r) & near}, key=_natural)]
    if bad := [r for r in parts if r not in movable]:
        raise ValueError(f"these parts are locked, are no small two-pin parts or share no net with the block's ICs: {bad}")
    nets = sorted({n for r in movable for n in nets_of(r) if len(b.pads[n]) > 1})
    every = Spec(Scope(None, None))
    power, pairs = set(every.undecided(b, classes)), [p for p in every.undecided_pairs(b) if set(p) & set(nets)]

    def part(r):
        box = b.yards.get(r) or b.bodies.get(r)
        return dict(value=b.values[r], footprint=b.kinds[r].rpartition(":")[2], size=box and [round(box.w, 1), round(box.h, 1)], side="front" if b.poses[r][3] == "F.Cu" else "back",
                    pins={p.name: p.net for p in sorted(pads[r], key=lambda p: _natural(p.name))})

    def beside(r):
        """The parts with more than two pins drawn nearest to r among those it shares a net with, on r's sheet: [[ref, mm on paper]]."""
        near = {q.ref: min((math.dist(u[1:], v[1:]) for u in drawn[r] for v in drawn[q.ref] if u[0] == v[0]), default=None)
                for n in nets_of(r) for q in b.pads[n] if len(pads[q.ref]) > 2 and r in drawn and q.ref in drawn}
        return sorted(([o, round(d)] for o, d in near.items() if d is not None), key=lambda v: (v[1], v[0]))[:3]

    fixed = sorted({p.ref for n in nets for p in b.pads[n]} - {*movable}, key=_natural)
    return dict(
        seeds=list(seeds), ground=ground, min_track_mm=classes.board_min, default_track_mm=classes.default,
        movable={r: dict(part(r), **({"drawn_beside": d} if r not in seeds and (d := beside(r)) else {})) for r in movable},
        fixed={r: dict(value=b.values[r], footprint=b.kinds[r].rpartition(":")[2], at=[round(v, 1) for v in b.poses[r][:2]], side=part(r)["side"], **({"pins": part(r)["pins"]} if r in stay else {})) for r in fixed},
        nets={n: dict(pads=sorted((f"{p.ref}.{p.name}" for p in b.pads[n]), key=_natural), track_mm=classes.width(n), clearance_mm=classes.clearance(n), power=n in power,
                      pour=sorted({l for m, layers, _ in b.pours if m == n for l in layers}), locked=sum(c.locked for c in b.copper if c.net == n)) for n in nets},
        pairs=[list(p) for p in pairs], **({"stay": list(stay)} if stay else {}), **({"parts": [*seeds, *(r for r in parts if r not in seeds)]} if parts else {}))


def _natural(s):
    return [(0, int(t), "") if t.isdigit() else (1, 0, t) for t in re.findall(r"\d+|\D+", s)]


def text(f):
    """The facts as the model reads them."""
    def nets(p):
        pins = collections.defaultdict(list)
        for pin, net in p["pins"].items():
            pins[net].append(pin)
        return " ".join(f"{'/'.join(v)}={n}" for n, v in pins.items())

    def part(r, p):
        size = " {}x{} mm".format(*p["size"]) if p["size"] else ""
        beside = "; drawn beside " + ", ".join(f"{o} ({mm})" for o, mm in p["drawn_beside"]) if p.get("drawn_beside") else ""
        return f"{r} {p['value']} [{p['footprint']}{size}, {p['side']}]: " + nets(p) + beside

    def net(n, v):
        more = f" and {len(v['pads']) - SHOWN} more" if len(v["pads"]) > SHOWN else ""
        notes = [f"track {v['track_mm']}", f"clearance {v['clearance_mm']}", *(["LIKELY POWER"] if v["power"] else []), *(["pour on " + "/".join(v["pour"])] if v["pour"] else []),
                 *([f"{v['locked']} LOCKED tracks"] if v["locked"] else [])]
        return f"{n} ({len(v['pads'])} pads, {', '.join(notes)}): {' '.join(v['pads'][:SHOWN])}{more}"

    stay = f" Built around {', '.join(f['stay'])}, which stays: small parts that serve it may join the block, it may not itself." if f.get("stay") else ""
    stay += f" The parts are chosen already: allowed_refs must be exactly {', '.join(f['parts'])}." if f.get("parts") else ""
    return "\n".join([
        f"Block seeds: {', '.join(f['seeds']) or 'none'}.{stay} Ground net: {f['ground']}. Minimum track {f['min_track_mm']} mm, default {f['default_track_mm']} mm.",
        "\nPARTS THAT MAY JOIN THE BLOCK (the number after a part drawn beside it is their distance on the schematic sheet)", *(part(r, p) for r, p in f["movable"].items()),
        "\nPARTS THAT STAY", *(f"{r} {p['value']} [{p['footprint']}, {p['side']}] at {p['at'][0]}, {p['at'][1]}" + (": " + nets(p) if "pins" in p else "") for r, p in f["fixed"].items()),
        "\nNETS", *(net(n, v) for n, v in f["nets"].items()),
        "\nLIKELY DIFFERENTIAL PAIRS: " + (", ".join(" / ".join(p) for p in f["pairs"]) or "none")])


# --- the answer, and the spec made from it ---

_list = lambda item: {"type": "array", "items": item}
_object = lambda **p: {"type": "object", "properties": p, "required": list(p), "additionalProperties": False}
_text, _mm = {"type": "string"}, {"type": "number"}
SCHEMA = _object(
    why=_text, allowed_refs=_list(_text), decouple=_list(_object(part=_text, serves=_text)),
    net_width=_list(_object(nets=_list(_text), min_width_mm=_mm, neck_width_mm=_mm, max_neck_mm=_mm)), no_width_rule=_list(_text),
    diff_pair=_list(_object(net_p=_text, net_n=_text, width_mm=_mm, gap_mm=_mm, max_skew_mm=_mm, max_uncoupled_mm=_mm)), no_pair_rule=_list(_text),
    apart=_list(_object(a=_text, b=_text, mm=_mm)), route_first=_list(_text))


def to_edge(b, bbox, near=4):
    """A box edge up to `near` mm inside the board edge moves out to it: a strip the router may not use but nothing else needs only refuses layouts."""
    pts = [p for way in outline(b) for p in way]
    if not pts:
        return bbox
    edge = [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]
    return [e if 0 < (v - e) * (1 if i < 2 else -1) <= near else v for i, (v, e) in enumerate(zip(bbox, edge))]


def frozen_pours(b, refs):
    """[(IC, net)]: pours drawn to fit an IC in `refs`. They stay where they are, so the IC cannot leave: a net other than ground whose pours
    are only on outer layers, one of them with its own outline and not just a rectangle, and on a layer of the
    IC's own pin: a pin that reaches the pour through a via can take a new one anywhere above it."""
    count, ground = collections.Counter(p.ref for ps in b.pads.values() for p in ps), max(b.pads, key=lambda n: len(b.pads[n]))
    layers, shaped = collections.defaultdict(set), set()
    for net, on, pts in b.pours:
        layers[net] |= {*on}
        if len(pts) > 4:
            shaped.add(net)
    fitted = {n for n in shaped if n != ground and layers[n] <= {"F.Cu", "B.Cu"}}
    return sorted({(p.ref, n) for n in fitted for p in b.pads[n] if p.ref in refs and count[p.ref] > 2 and layers[n] & {*p.layers}})


def build(answer, folder, f, refs=None):
    """The answer as a checked spec (the JSON form Spec.parse reads), with nets and boxes derived from the board. ValueError says what to correct.
    `refs` replaces the answer's own choice of parts, for a benchmark whose start board has only those lifted; rules about other parts and nets are dropped then."""
    b, classes, a = Board(board_file(folder)), Classes(board_file(folder)), answer
    if not (forced := refs is not None):
        refs = list(dict.fromkeys(a["allowed_refs"]))
        if bad := [r for r in refs if r not in f["movable"]]:
            raise ValueError(f"allowed_refs names parts that may not move: {bad}")
        if bad := [r for r in f["seeds"] if r not in refs]:
            raise ValueError(f"allowed_refs must hold the seeds; missing: {bad}")
    nets = sorted({n for r in refs for n in b.nets_of(r) if len(b.pads[n]) > 1} - b.zone_nets)
    if bad := {n: [r for r in refs if r in {p.ref for p in b.pads[n]}] for n in nets if any(c.locked for c in b.copper if c.net == n)}:
        raise ValueError(f"nets with locked tracks cannot be rerouted, so these parts must stay out of the block: {bad}")
    if bad := frozen_pours(b, refs):
        raise ValueError(f"these ICs sit in a pour drawn for them, which does not move along: {bad}")

    owners = {}
    for d in a["decouple"]:
        if owners.setdefault(d["part"], d["serves"]) != d["serves"]:
            raise ValueError(f"decouple gives {d['part']} two owners")
    hard = {k: a[k] for k in ("net_width", "no_width_rule", "diff_pair", "no_pair_rule", "apart")}
    first = a["route_first"]
    if forced:
        own = {*nets}
        owners = {r: o for r, o in owners.items() if r in refs}
        hard = dict(net_width=[dict(r, nets=n) for r in a["net_width"] if (n := [n for n in r["nets"] if n in own])], no_width_rule=[n for n in a["no_width_rule"] if n in own],
                    diff_pair=[r for r in a["diff_pair"] if {r["net_p"], r["net_n"]} <= own], no_pair_rule=[n for n in a["no_pair_rule"] if n in own],
                    apart=[r for r in a["apart"] if {r["a"], r["b"]} <= own])
        first = [n for n in first if n in own]
    ruled = [*(n for r in hard["net_width"] for n in r["nets"]), *hard["no_width_rule"], *(n for r in hard["diff_pair"] for n in (r["net_p"], r["net_n"])),
             *(n for r in hard["apart"] for n in (r["a"], r["b"])), *first]
    if bad := sorted({n for n in ruled if n not in nets}):
        raise ValueError(f"rules may only name nets that the block's parts are on and that have no pour; not these: {bad}")

    boxes = [b.yards.get(r) for r in refs]
    corners = [(p.x + s * math.hypot(p.w, p.h) / 2, p.y + s * math.hypot(p.w, p.h) / 2) for p in boxes if p for s in (-1, 1)] + [(p.x, p.y) for ps in b.pads.values() for p in ps if p.ref in refs]
    around = lambda pts, mm: [round(end(p[i] for p in pts) + d * mm, 1) for end, d in ((min, -1), (max, 1)) for i in (0, 1)]
    place = around(corners, PLACE_MM)
    reach = [(p.x, p.y) for n in nets for p in b.pads[n]]
    spec = dict(version=1, goal=f"Place and route {', '.join(f['seeds']) + ' with their small parts' if f['seeds'] else 'the small parts of ' + ', '.join(f['stay'])}: short direct traces, few vias, tidy rows.", cleanliness=True,
                scope=dict(allowed_refs=refs, allowed_nets=nets, place_bbox=place,
                           allowed_bbox=to_edge(b, around([*reach, place[:2], place[2:]], ROUTE_MM + RAIL_MM * any(len(b.pads[n]) > RAIL_PADS for n in nets)))),
                hard_constraints=hard, route_first=first, decouple=owners)
    if forced:   # the parts may bring a net the answer left out
        s = Spec.parse(spec)
        hard["no_width_rule"] = hard["no_width_rule"] + s.undecided(b, classes)
        hard["no_pair_rule"] = hard["no_pair_rule"] + [n for p in s.undecided_pairs(b) for n in p]
    Spec.parse(spec).check(b, classes)
    return spec


def rule(f):
    """The baseline without a model: the same facts, the same form of answer. A small part goes with the part of three or more pins it shares the most
    signals with, then the most rails, and of several with the one it is drawn beside. Without a schematic to decide, it stays where it is unless
    only seeds are left to choose from. A supply keeps its net class's width."""
    pins = collections.defaultdict(lambda: collections.defaultdict(list))   # part: net: pins
    for n, v in f["nets"].items():
        for ref, _, pin in (p.rpartition(".") for p in v["pads"]):
            pins[ref][n].append(pin)
    refs, owners, core = list(f["seeds"]), [], {*f["seeds"], *f.get("stay", ())}
    big = {r for r in pins if r in f["seeds"] or r in f["fixed"] and not MOVABLE.fullmatch(r)}
    capped = {n for r, p in f["movable"].items() if r[0] == "C" and f["ground"] in p["pins"].values() for n in p["pins"].values()}
    supplies = {n for n in capped if n in f["nets"] and f["nets"][n]["power"]}   # a name alone is no proof: /MISO_1V8 is a signal
    rail = lambda n: len(f["nets"][n]["pads"]) > RAIL_PADS
    for r, p in f["movable"].items():
        if r in f["seeds"]:
            continue
        shared = {o: (sum(not rail(n) for n in both), len(both)) for o in big if (both := {*p["pins"].values()} & {*pins[o]})}
        tied = sorted((o for o in shared if shared[o] == max(shared.values())), key=_natural)
        owner = next((o for o, _ in p.get("drawn_beside", []) if o in tied), None) or (tied[0] if tied and (len(tied) == 1 or {*tied} <= core) else None)
        if owner not in core:
            continue
        refs.append(r)
        if r[0] == "C" and (supply := supplies & {*p["pins"].values()}) and f["ground"] in p["pins"].values():
            at = pins[owner][supply.pop()]
            owners.append(dict(part=r, serves=f"{owner}.{at[0]}" if len(at) == 1 else owner))
    nets = {n for r in refs for n in f["movable"][r]["pins"].values() if n in f["nets"] and not f["nets"][n]["pour"]}
    widths = collections.defaultdict(list)
    for n in sorted(nets & supplies):
        widths[f["nets"][n]["track_mm"]].append(n)
    # shortcut: every likely pair is declared not to be one, give it a rule from the net class if a task ever has a pair
    return dict(why="rule", allowed_refs=refs, decouple=owners, net_width=[dict(nets=n, min_width_mm=w, neck_width_mm=min(w, f["default_track_mm"]), max_neck_mm=3) for w, n in widths.items()],
                no_width_rule=sorted(n for n in nets - supplies if f["nets"][n]["power"]), diff_pair=[], no_pair_rule=sorted({n for p in f["pairs"] for n in p if n in nets}), apart=[], route_first=[])


# --- the model ---

PROMPT = """You are the lead engineer for one block of a PCB. A deterministic program will place and route it; you write its rules. It already minimises track length, vias, crossings and untidy rows, so state only what it cannot know: the circuit.

You get the netlist facts around the block's seed ICs. The positions of parts that may move are withheld. Fill in every field; use an empty list where nothing applies.

why: the circuit in at most three sentences.
allowed_refs: the seeds, and each small part that belongs to them electrically: their decoupling, feedback, pull-ups, series and filter parts. Leave out parts that serve an IC outside the block, even on a shared rail.
decouple: for each chosen capacitor between a supply and ground, the pin it must stand beside, as "U4.5", or "U4" if any of its supply pins will do. Give every supply pin its own capacitor before any gets a second, the smallest values nearest the pins that switch fastest. Never name a part you did not choose. A filter capacitor on a signal net needs no entry, because track length already pulls it in.
net_width: minimum widths for supply and switching nets, from the current they carry. A track may narrow to neck_width_mm for up to max_neck_mm at a pad; neck_width_mm must not be below the minimum track. Wider than the current needs makes a dense block unroutable.
no_width_rule: every net marked LIKELY POWER that the chosen parts are on, has no pour, and needs no rule of its own, such as a signal whose name only looks like a supply.
diff_pair / no_pair_rule: decide each likely pair that the chosen parts are on, by rule or by listing both nets.
apart: pairs of nets that must keep a distance, such as a converter's switch node and its feedback. Only where it matters.
route_first: the few nets that most need the direct path, most critical first.
Rules may only name nets that a chosen part is on and that have no pour."""


class NoAnswer(Exception):
    """The model gave nothing usable. The call counts all the same."""


class CapReached(Exception):
    pass


class Failed(RuntimeError):
    """No login, no network, a usage limit, or a session that had tools: another call would fare no better."""


def _env():
    """The environment without the session this may run inside."""
    return {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE") or k in ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN")}


def picture(png):
    return dict(type="image", source=dict(type="base64", media_type="image/png", data=base64.b64encode(png).decode()))


def _line(blocks):
    """One user message as `claude -p --input-format stream-json` reads it."""
    return json.dumps(dict(type="user", message=dict(role="user", content=blocks))) + "\n"


class Frontier:
    """Asks through headless Claude Code (`claude -p`) on the user's own login: no tools, and a new process in an empty folder with every customization off,
    so nothing but the prompt reaches the model. Every call is in the ledger file before it starts, and none starts once the ledger holds max_calls."""

    def __init__(self, ledger, max_calls, model=MODEL, effort=EFFORT, run=subprocess.run, max_usd=math.inf, guard=lambda *texts: None):
        self.guard = guard   # called with every text before it is sent; it raises if something in it is private
        self.ledger, self.max_calls, self.model, self.effort, self.run, self.max_usd = Path(ledger), max_calls, model, effort, run, max_usd

    def calls(self):
        return sum(json.loads(l)["type"] == "call" for l in self.ledger.read_text().splitlines()) if self.ledger.exists() else 0

    def _log(self, **row):
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        with open(self.ledger, "a") as out:
            fcntl.flock(out, fcntl.LOCK_EX)   # or _begin of an arm beside this one could read half a line
            out.write(json.dumps(row) + "\n")

    def _begin(self, **note):
        """Enter one call in the ledger and return its number. The lock is for arms that run side by side: without it two could take the last call."""
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        with open(self.ledger, "a+") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            f.seek(0)
            rows = [json.loads(l) for l in f]
            n, usd = sum(r["type"] == "call" for r in rows), sum(r.get("list_price_usd") or 0 for r in rows)
            if n >= self.max_calls:
                raise CapReached(f"{n} of {self.max_calls} calls are used")
            if usd >= self.max_usd:
                raise CapReached(f"{usd:.2f} of {self.max_usd} USD are used")
            f.write(json.dumps(dict(type="call", n=n + 1, model=self.model, effort=self.effort, **note)) + "\n")
        return n + 1

    def _command(self, system, pictures):
        return ["claude", "-p", "--safe-mode", "--tools", "", "--strict-mcp-config", "--no-session-persistence", "--output-format", "stream-json", "--verbose", *(["--input-format", "stream-json"] if pictures else []),
                "--model", self.model, "--effort", self.effort, "--system-prompt", system]

    def _reply(self, n, rows, stderr, usd=0):
        """The text of a finished call, entered in the ledger and checked. `usd`: what the conversation had cost before this call."""
        start = next((r for r in rows if r.get("subtype") == "init"), {})
        end = next((r for r in rows if r["type"] == "result"), {})
        models = sorted({r["message"]["model"] for r in rows if r["type"] == "assistant"})
        price = end.get("total_cost_usd")
        self._log(type="reply", n=n, tools=start.get("tools"), mcp=[m["name"] for m in start.get("mcp_servers") or []], models=models, turns=end.get("num_turns"), usage=end.get("usage"),
                  list_price_usd=price and round(price - usd, 6), session_usd=price, s=round((end.get("duration_ms") or 0) / 1000, 1), error=end.get("is_error", True), text=end.get("result"), stderr=stderr[-500:])
        if not end or end.get("is_error"):   # login, limit or network trouble: the next call would only be wasted too
            raise Failed(f"claude -p failed: {end.get('result') or stderr[-500:]}")
        if start.get("tools") or start.get("mcp_servers"):
            raise Failed(f"the session had tools: {start.get('tools')} {start.get('mcp_servers')}")
        if models != [self.model]:
            raise NoAnswer(f"answered by {models}")
        return end["result"]

    def ask(self, system, content, schema, images=(), **note):
        """The model's answer, checked against `schema`. `images`: PNG files, shown after the text. They go inline, because without tools it can open no file."""
        self.guard(system, content)
        n = self._begin(**note)
        # --json-schema would hand the model a tool and let it take several turns, so the schema goes into the prompt and is checked here
        system += "\n\nReply with one JSON object that fits this schema, and nothing else:\n" + json.dumps(schema)
        if images:
            content = _line([dict(type="text", text=content), *(picture(Path(p).read_bytes()) for p in images)])
        with tempfile.TemporaryDirectory() as empty:
            try:
                p = self.run(self._command(system, images), input=content, capture_output=True, text=True, timeout=TIMEOUT_S, cwd=empty, env=_env())
            except subprocess.TimeoutExpired as e:
                self._log(type="reply", n=n, error="timeout")
                raise NoAnswer("timeout") from e
        reply = self._reply(n, [json.loads(l) for l in p.stdout.splitlines() if l.startswith("{")], p.stderr)
        try:
            answer = json.loads(reply[reply.index("{"):reply.rindex("}") + 1])   # it may come in a code fence
            check_args(answer, schema, "the answer")
        except (ValueError, Rejected) as e:
            raise NoAnswer(f"not the JSON asked for: {e}") from e
        return answer

    def spec(self, folder, f, **note):
        """(answer, spec, tries), or (None, None, tries) if none of TRIES answers passes. A correction is a new request with the last answer and what was wrong with it."""
        told, tries = text(f), []
        for k in range(TRIES):
            try:
                answer = self.ask(PROMPT, told, SCHEMA, attempt=k, **note)
            except NoAnswer as e:
                tries.append(dict(error=str(e)))
                continue
            try:
                spec = build(answer, folder, f, f.get("parts"))
                return answer, spec, [*tries, dict(answer=answer)]
            except ValueError as e:
                tries.append(dict(answer=answer, error=str(e)))
                told = f"{text(f)}\n\nYOUR LAST ANSWER\n{json.dumps(answer)}\n\nIt was refused: {e}\nCorrect that and answer in full again."
        return None, None, tries


class Talk:
    """One open conversation over `claude -p`, for a model that keeps its history. Every message is a call in the ledger of `frontier`. No tools either."""

    def __init__(self, frontier, system, popen=subprocess.Popen, **note):
        frontier.guard(system)
        self.frontier, self.note, self.usd = frontier, note, 0
        self.empty, self.err = tempfile.TemporaryDirectory(), tempfile.TemporaryFile("w+")
        self.p = popen(frontier._command(system, True), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err, text=True, cwd=self.empty.name, env=_env())

    def say(self, blocks):
        self.frontier.guard(*(b["text"] for b in blocks if b["type"] == "text"))
        n, rows = self.frontier._begin(**self.note), []
        late = threading.Timer(TIMEOUT_S, self.p.kill)
        late.start()
        try:
            self.p.stdin.write(_line(blocks))
            self.p.stdin.flush()
            for l in self.p.stdout:
                if l.startswith("{"):
                    rows.append(json.loads(l))
                    if rows[-1]["type"] == "result":
                        break
        except BrokenPipeError:   # it has ended; _reply says why
            pass
        finally:
            late.cancel()
        self.err.seek(0)
        spent, self.usd = self.usd, next((r.get("total_cost_usd") or self.usd for r in rows if r["type"] == "result"), self.usd)   # the price reported is that of the conversation so far
        return self.frontier._reply(n, rows, self.err.read(), spent)

    def close(self):
        self.p.stdin.close()
        try:
            self.p.wait(10)
        except subprocess.TimeoutExpired:
            self.p.kill()
        self.empty.cleanup()
        self.err.close()
