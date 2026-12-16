"""Edit tools. Every edit is atomic: it is built and verified on a scratch copy, then replaces the board."""
import collections
import contextlib
import itertools
import json
import math
import re
import subprocess
import tempfile
import time
from pathlib import Path

from .board import Board, Copper, changed_nets, moved, outline, overlap, pad_to_track, point_to_track, top_blocks, track_length
from .evaluate import drc, errors
from .krt import krt, pattern
from .project import board_file, copy_project
from .spec import Classes, Spec


class Rejected(Exception):
    """The edit was refused and the board is unchanged."""


def _schema(description, required, **properties):
    return {"description": description, "parameters": {"type": "object", "properties": properties, "required": required}}


SNAP_MM, NEAR_MM = 3, 7   # how far from the requested spot a part may end up: a plain move, and place_near
TRIES = 3   # free-looking spots to try before giving up
_NUM, _STR = {"type": "number"}, {"type": "string"}
_ANGLE = {**_NUM, "description": "Final rotation of the part in degrees."}
_ROUTE = {"type": "boolean", "description": "Default true: reroute its nets now. false: leave them open, which is faster when placing several parts before routing."}
_VIA = {**_NUM, "description": "Cost of one via in mm of track, 0 to 1000. Default 7.5."}
_LAYERS = {"type": "object", "additionalProperties": _NUM, "description": "Cost multiplier per copper layer, e.g. {\"B.Cu\": 3}. -1 forbids a layer."}
# What a model is told about each tool, and what its arguments are checked against.
SCHEMAS = {
    "reroute_net": _schema("Remove a signal net's tracks and route it again. On a zone (plane) net, only reconnect its open pads.", ["net"], net=_STR,
                           via_cost=_VIA, layer_costs=_LAYERS,
                           waypoints={"type": "array", "items": {"type": "array", "items": _NUM, "minItems": 2, "maxItems": 2}, "description": "Points [x, y] in mm that the route should pass."}),
    "reroute_nets": _schema("Remove one or more nets and route them again in the order given, as one edit. The way past a blocker: list your net first, then the net in its way.", ["nets"],
                            nets={"type": "array", "items": _STR, "minItems": 1}, via_cost=_VIA, layer_costs=_LAYERS),
    "rip_up_nets": _schema("Remove all tracks of these signal nets. They stay open until you reroute them.", ["nets"], nets={"type": "array", "items": _STR}),
    "place_near": _schema("Place a part as close as possible to a pad it connects to, in the nearest free spot. It is turned to suit unless angle is given.", ["ref", "pad"], ref=_STR,
                          pad={**_STR, "description": "The other part's pad, such as U1.21."}, angle=_ANGLE, route=_ROUTE),
    "place_at": _schema("Place a part's centre at x, y in mm, as read from the picture. If that overlaps something, it goes to the nearest free spot within 3 mm.", ["ref", "x", "y"],
                        ref=_STR, x=_NUM, y=_NUM, angle=_ANGLE, route=_ROUTE),
    "move_component": _schema("Move a part by dx, dy in mm. If it would overlap something there, it goes to the nearest free spot within 3 mm.", ["ref", "dx", "dy"], ref=_STR, dx=_NUM, dy=_NUM, route=_ROUTE),
    "rotate_component": _schema("Rotate a part by an angle in degrees.", ["ref", "angle"], ref=_STR, angle=_NUM, route=_ROUTE),
}


def check_args(value, schema, where="arguments"):
    """The small part of JSON Schema that SCHEMAS uses. Raises Rejected."""
    kind = schema["type"]
    ok = {"string": isinstance(value, str), "array": isinstance(value, list), "object": isinstance(value, dict), "boolean": isinstance(value, bool),
          "number": isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)}[kind]
    if not ok:
        raise Rejected(f"bad arguments: {where} must be a {kind}")
    if kind == "array":
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", math.inf):
            raise Rejected(f"bad arguments: {where} has {len(value)} items")
        for i, v in enumerate(value):
            check_args(v, schema["items"], f"{where}[{i}]")
    elif kind == "object":
        missing = [k for k in schema.get("required", ()) if k not in value]
        extra = [k for k in value if k not in schema.get("properties", value)]
        if missing or extra:
            raise Rejected(f"bad arguments: missing {missing}, unknown {extra}")
        for k, v in value.items():
            check_args(v, schema.get("properties", {}).get(k) or schema["additionalProperties"], k)


class Tools:

    def __init__(self, work, spec=None, krt_timeout=300):
        self.work, self.spec, self.krt_timeout = Path(work), spec or Spec(), krt_timeout
        self.scope = self.spec.scope
        self.pcb = board_file(work)
        self.board = Board(self.pcb)
        self.classes = Classes(self.pcb)
        self.spec.check(self.board, self.classes)
        self.widths = {n: w for n in self.board.pads if (w := self.board.widths(n))}   # of the starting board
        self.known = {"violations": []}          # latest full DRC, set by the transaction loop
        self.ms = collections.Counter()          # time spent since the loop last cleared it

    def reload(self):
        self.board = Board(self.pcb)

    def call(self, name, args):
        if name not in SCHEMAS:
            raise Rejected(f"unknown tool {name!r}")
        args = {k: v for k, v in args.items() if v is not None}   # models often send null for "not given"
        check_args(args, SCHEMAS[name]["parameters"])
        return getattr(self, name)(**args)

    # --- tools ---

    def layers(self):
        return re.findall(r'^\s*\(\d+ "([^"]+)" (?:signal|power|mixed|jumper)', self.board.text, re.M)

    def describe_parts(self):
        """Where each part named in the scope sits, and the nearest pad it has to reach on every signal net.
        Pads of parts that stay put are preferred, because the others may be out of place themselves."""
        b, out = self.board, []
        for ref in self.scope.allowed_refs or []:
            links = []
            for n in sorted(b.nets_of(ref) - b.zone_nets):
                mine, others = [p for p in b.pads[n] if p.ref == ref], [p for p in b.pads[n] if p.ref != ref]
                others = [p for p in others if not self.scope.can_move(p.ref)] or others
                if others:
                    p, q = min(((p, q) for p in mine for q in others), key=lambda pq: math.dist(pq[0][3:5], pq[1][3:5]))
                    links.append(dict(net=n, pins=len(b.pads[n]), pin=p.name, pad=[p.x, p.y], nearest=f"{q.ref}.{q.name}", at=[q.x, q.y], mm=round(math.dist(p[3:5], q[3:5]), 1)))
            out.append(dict(ref=ref, at=list(b.poses[ref][:2]), angle=b.poses[ref][2], connects=links))
        return out

    def describe_net(self, net, limit=12):
        """Facts about one net for a policy. Not an edit tool."""
        b = self.board
        pads, mine = b.pads[net], [c for c in b.copper if c.net == net]
        x0, y0, x1, y1 = min(p.x for p in pads) - 1, min(p.y for p in pads) - 1, max(p.x for p in pads) + 1, max(p.y for p in pads) + 1
        layers, others = collections.Counter(), collections.Counter()
        for c in b.copper:
            if c.kind != "via" and c.net == net:
                layers[c.layer] += track_length(c)
            elif c.kind != "via" and any(x0 <= x <= x1 and y0 <= y <= y1 for x, y in c.points):
                others[c.net] += track_length(c)
        near = {r: [x, y] for r, (x, y, *_) in b.poses.items() if self.scope.can_move(r) and x0 - 1 <= x <= x1 + 1 and y0 - 1 <= y <= y1 + 1}
        return dict(net=net, pad_count=len(pads),
                    pads=[f"{p.ref}.{p.name} at ({p.x}, {p.y}) {'/'.join(l for l in p.layers if l.endswith('.Cu'))}" for p in pads[:limit]],
                    track_mm_by_layer={l: round(v, 1) for l, v in layers.items()}, vias_at=[c.points[0] for c in mine if c.kind == "via"][:limit],
                    movable_parts_nearby=dict(list(near.items())[:limit]), other_nets_in_area=[n for n, _ in others.most_common(limit)])

    def blockers(self, net, gap=.2, step=.2):
        """What lies on the straight lines between a net's pads: other nets' tracks and vias, and other parts' pads, in order."""
        b, pads, found = self.board, self.board.pads[net], {}
        joined, todo = pads[:1], list(pads[1:])
        while todo:
            p, q = min(((p, q) for p in joined for q in todo), key=lambda pq: math.dist(pq[0][3:5], pq[1][3:5]))
            joined.append(q)
            todo.remove(q)
            n = max(1, math.ceil(math.dist(p[3:5], q[3:5]) / step))
            line = [(p.x + (q.x - p.x) * i / n, p.y + (q.y - p.y) * i / n) for i in range(n + 1)]
            same = [l for l in p.layers if l in q.layers or "*.Cu" in q.layers]
            on = lambda layers: not same or "*.Cu" in same or "*.Cu" in layers or bool({*same} & {*layers})
            hits = []
            for c in b.copper:
                if c.net != net and (c.kind == "via" or on([c.layer])):
                    if (i := next((i for i, pt in enumerate(line) if point_to_track(pt, c) < c.size / 2 + gap), None)) is not None:
                        hits.append((i, f"{'via' if c.kind == 'via' else 'track'} of {c.net}"))
            for o in (o for ps in b.pads.values() for o in ps if o.net != net and on(o.layers)):
                if (i := next((i for i, pt in enumerate(line) if o.covers(pt)), None)) is not None:
                    hits.append((i, f"pad {o.ref}.{o.name}"))
            found.update(dict.fromkeys(h for _, h in sorted(hits)))
        return list(found)[:8]

    def rip_up_nets(self, nets):
        """Ripping up half of a differential pair takes the other half with it."""
        self._routable(nets)
        nets = sorted({*nets, *(p for n in nets if (p := self._partner(n)))})
        self._routable(nets)
        zone = sorted(set(nets) & self.board.zone_nets)
        if zone:
            raise Rejected(f"zone nets are never ripped up as a whole: {zone}")
        with self._scratch() as s:
            s.write(s.board.without(self._unlocked(nets)))
            return self._accept(s, set(nets))

    def reroute_net(self, net, layer_costs=None, via_cost=None, waypoints=None):
        """via_cost is in mm of track. layer_costs maps copper layer names to multipliers; -1 forbids a layer."""
        nets = [net] + ([p] if (p := self._partner(net)) else [])
        self._routable(nets)
        options = self._costs(via_cost, layer_costs)
        if net in self.board.zone_nets:
            if options or waypoints:
                raise Rejected("a zone net can only have its open pads reconnected, so it takes no options")
            with self._scratch() as s:
                self._route(s, [net])
                return self._accept(s, {net})
        if waypoints and len(nets) > 1:
            raise Rejected("waypoints are not supported for differential pairs")
        self._unlocked(nets)
        with self._scratch() as s:
            guide = self._draw_guide(s, net, waypoints) if waypoints else None
            incomplete = self._route(s, nets, "--force-reroute", *options, *(["--guide-corridor", "--guide-corridor-layer", guide] if guide else []))
            if guide:
                s.write(_without_layer(s.board.text, guide))
            result = self._accept(s, set(nets))
        # The router's view of the requested nets only. The DRC at the end of the transaction is what counts.
        result["incomplete"] = incomplete or not all(any(c.net == n for c in self.board.copper) for n in nets)
        if waypoints:
            tracks = [c for c in self.board.copper if c.net == net and c.kind != "via"]
            result["waypoint_miss_mm"] = [round(min((point_to_track(w, c) for c in tracks), default=math.inf), 2) for w in waypoints]
        return result

    def reroute_nets(self, nets, via_cost=None, layer_costs=None):
        """Rip up all of them first, so an earlier net can use the space of a later one."""
        self._routable(nets)
        nets = list(dict.fromkeys(m for n in nets for m in (n, self._partner(n)) if m))
        self._routable(nets)
        if zone := sorted(set(nets) & self.board.zone_nets):
            raise Rejected(f"zone nets are never ripped up: {zone}")
        options = self._costs(via_cost, layer_costs)
        with self._scratch() as s:
            s.write(s.board.without(self._unlocked(nets)))
            incomplete = False
            kind = lambda n: (self._width(n), self._neck(n), self._partner(n) in nets)
            for _, run in itertools.groupby(nets, kind):   # one router call per run of nets with the same width
                incomplete |= self._route(s, list(run), "--ordering", "original", *options)
            result = self._accept(s, set(nets))
        result["incomplete"] = incomplete or not all(any(c.net == n for c in self.board.copper) for n in nets)
        return result

    def _costs(self, via_cost, layer_costs):
        options = []
        if via_cost is not None:
            if not 0 <= via_cost <= 1000:
                raise Rejected("via_cost must be between 0 and 1000 mm")
            options += ["--via-cost", round(via_cost * 10)]
        if layer_costs:
            layers = re.findall(r'^\s*\(\d+ "([^"]+\.Cu)"', self.board.text, re.M)
            if set(layer_costs) - set(layers):
                raise Rejected(f"unknown layers {sorted(set(layer_costs) - set(layers))}; the board has {layers}")
            options += ["--layers", *layers, "--layer-costs", *[layer_costs.get(l, 1) for l in layers]]
        return options

    def move_component(self, ref, dx, dy, route=True):
        return self._pose(ref, dx, dy, 0, route)

    def place_at(self, ref, x, y, angle=None, route=True):
        if ref not in self.board.poses:
            raise Rejected(f"unknown part {ref!r}")
        x0, y0, rot, _ = self.board.poses[ref]
        return self._pose(ref, x - x0, y - y0, 0 if angle is None else angle - rot, route)

    def place_near(self, ref, pad, angle=None, route=True):
        b = self.board
        there = next((p for ps in b.pads.values() for p in ps if f"{p.ref}.{p.name}" == pad and p.ref != ref), None)
        if not there:
            raise Rejected(f"{pad!r} is not a connected pad of another part; pads are named like U1.21")
        if ref not in b.poses:
            raise Rejected(f"unknown part {ref!r}")
        x0, y0, rot, _ = b.poses[ref]
        own = {p.name: p for ps in b.pads.values() for p in ps if p.ref == ref}
        mine = min((p for p in own.values() if p.net == there.net), key=lambda p: math.dist(p[3:5], there[3:5]), default=None)
        fixed = {n: [q for q in b.pads[n] if q.ref != ref and not self.scope.can_move(q.ref)] or [q for q in b.pads[n] if q.ref != ref] for n in b.nets_of(ref) - b.zone_nets}

        def centre(turn):   # where the part's centre goes when its pad lands on the target pad
            dx, dy = _turned(mine, (x0, y0), turn) if mine else (0, 0)
            return there.x - dx, there.y - dy

        def reach(turn):   # total distance to its other connections; ties go to the turn that points the part away from the target's own part
            cx, cy = centre(turn)
            at = {p.name: (cx + dx, cy + dy) for p in own.values() for dx, dy in [_turned(p, (x0, y0), turn)]}
            far = sum(min(math.dist(at[p.name], q[3:5]) for q in fixed[p.net]) for p in own.values() if fixed.get(p.net))
            return round(far, 2), -round(math.dist((cx, cy), b.poses[there.ref][:2]), 2), turn
        turn = min((0, 90, 180, 270), key=reach) if angle is None else angle - rot
        x, y = centre(turn)
        return self._pose(ref, x - x0, y - y0, turn, route, NEAR_MM)

    def rotate_component(self, ref, angle, route=True):
        return self._pose(ref, 0, 0, angle, route)

    # --- shared steps ---

    def _pose(self, ref, dx, dy, angle, route, radius=SNAP_MM):
        b = self.board
        if ref not in b.poses:
            raise Rejected(f"unknown part {ref!r}")
        if not self.scope.can_move(ref):
            raise Rejected(f"{ref} may not be moved")
        if not (dx or dy or angle % 360):
            raise Rejected("the move is zero")
        nets = b.nets_of(ref)
        zone, signal = nets & b.zone_nets, nets - b.zone_nets
        signal |= {p for n in signal if (p := self._partner(n))}
        if signal:
            self._routable(signal)
        with self._scratch() as s:
            lifted = b.without(self._unlocked(signal) + b.local_zone_copper(ref))
            x, y, rot, _ = b.poses[ref]
            s.write(lifted)
            spots = _free_spots(s.board, ref, (x + dx, y + dy), angle, radius, signal, self.classes, self.scope)
            spots = [q for q in spots if angle % 360 or math.dist(q, (x, y)) >= .05]
            if not spots:
                raise Rejected(f"no free spot for {ref} within {radius} mm of there")
            for i, (nx, ny) in enumerate(spots):
                try:
                    s.write(lifted)
                    self._run(s, "py_placer/place_pose.py", "set", ref, round(nx, 4), round(ny, 4),
                              "--rot", (rot + angle) % 360, "--allow-routed", "--snap", "--radius", 1)   # the search takes outlines as boxes
                    to = list(s.board.poses[ref][:2])
                    if not angle % 360 and math.dist(to, (x, y)) < .05:
                        raise Rejected(f"{ref} is already in the nearest free spot")
                    if any(not self.scope.inside((p.x, p.y)) for ps in s.board.pads.values() for p in ps if p.ref == ref):
                        raise Rejected(f"{ref} would leave allowed_bbox")
                    # place_pose does not check pads against existing tracks. Clear hits are found here; KiCad judges the rest.
                    if sure := _on_tracks(s.board, ref, signal, self.classes):
                        raise Rejected(f"{ref} would sit on existing tracks of {', '.join(sure[:3])}")
                    d = self._drc(s)
                    hit = errors(d, ref) - errors(self.known, ref)
                    del hit["starved_thermal"]   # its zone copper is not reconnected yet; the final DRC still counts this
                    if hit:
                        raise Rejected(f"{ref} would hit existing tracks there: {dict(hit)}")
                    break
                except Rejected:
                    if i == len(spots) - 1:
                        raise
            # Zone nets on which this part has no open pad are left out, because KRT would try to mend the rest of the net.
            # Zone pads are always reconnected: the scope seldom lets a policy do that itself.
            # The DRC at the end of the transaction counts what is open. Until then, go by the router's own report.
            still = [] if not route or not self._route(s, sorted(signal)) else sorted(signal)
            loose = sorted(n for n in zone if any(f"[{n}] of {ref} " in i["description"] for u in d["unconnected_items"] for i in u["items"]))
            still += loose if self._route(s, loose) else []
            result = self._accept(s, nets | signal, {ref}, b.local_zone_copper(ref))
        still += [n for n in sorted(signal) if n not in still and len(self.board.pads[n]) > 1 and not self.board.length(n)]
        return {**result, "now_at": [*to, self.board.poses[ref][2]], "maybe_open": still}

    def _routable(self, nets):
        if not nets or isinstance(nets, str):
            raise Rejected("give a list of at least one net")
        unknown = [n for n in nets if n not in self.board.pads]
        locked = [n for n in nets if not self.scope.can_route(n)]
        if unknown or locked:
            raise Rejected(f"unknown nets {unknown}" if unknown else f"nets outside allowed_nets: {locked}")

    def _unlocked(self, nets):
        mine = [c for c in self.board.copper if c.net in nets]
        if any(c.locked for c in mine):
            raise Rejected(f"KiCad-locked copper on {sorted({c.net for c in mine if c.locked})}")
        return mine

    def _partner(self, net):
        return self.spec.partner(self.board, net)

    def _route(self, s, nets, *options, again=False):
        pairs = [n for n in nets if self._partner(n) in nets]
        rest = [n for n in nets if n not in pairs]
        # Left alone, KRT narrows a power trace to the board minimum when space is tight, and DRC accepts it.
        # So ask for a width explicitly. KRT may still neck down at small pads;
        # _accept rejects the result if the net ends up too narrow.
        jobs = [("py_router/route_diff.py", [n, p], self._width(n)) for n in pairs if n < (p := self._partner(n))]
        width = self._width
        jobs += [("py_router/route.py", group, w) for (w, _), group in
                 sorted(_grouped(rest, lambda n: (width(n), self._neck(n))).items(), key=lambda kv: -(kv[0][0] or 0))]
        incomplete = False
        for script, group, w in jobs:
            if group:
                report = s.out / "report.json"
                report.unlink(missing_ok=True)
                rule, paired = self.spec.pair(group[0]), script.endswith("route_diff.py")
                with _min_width(s.pcb, self._neck(group[0])):
                    self._run(s, script, "--nets", *map(pattern, group), *options, *(["--track-width", w] if w else []),
                              *(["--diff-pair-gap", rule.gap_mm, "--diff-pair-intra-match", "--length-match-tolerance", rule.max_skew_mm] if rule else []),
                              "--json-out", report)
                r = json.loads(report.read_text()) if report.exists() else {}
                if paired and (len(r.get("routed_diff_pairs", ())) != 1 or r.get("uncoupled_diff_pairs")
                                       or r.get("single_ended_diff_pairs")):
                    # KRT falls back to two separate traces, which DRC and the score would both accept.
                    raise Rejected(f"could not route {group} as a coupled pair")
                incomplete |= r.get("pad_pairs_connected", 0) < r.get("pad_pairs_total", 0)
        if not again and (thinned := self._thin_ends(s, rest)):   # the wide piece may have been the only link to the next pad
            incomplete |= self._route(s, thinned, again=True)
        return incomplete

    def _thin_ends(self, s, nets):
        """Undo a KRT bug: after joining a pad with a thin track it leaves a piece of the wide one inside the pad, which touches the pads beside it. Returns the nets changed."""
        text, nets_changed = s.board.text, set()
        for c in sorted((c for c in s.board.copper if c.net in nets and c.kind == "segment"), key=lambda c: c.span, reverse=True):
            for p in s.board.pads[c.net]:
                thin = max(min(p.w, p.h), self.classes.board_min)
                grown = p._replace(w=p.w + .1, h=p.h + .1)   # KRT works on a 0.1 mm grid
                if c.size > thin and c.layer in p.layers and all(pad_to_track(grown, c._replace(kind="via", points=(q,))) == 0 for q in c.points):
                    text = text[:c.span[0]] + re.sub(r"\(width [\d.]+\)", f"(width {thin:g})", text[slice(*c.span)]) + text[c.span[1]:]
                    nets_changed.add(c.net)
                    break
        if nets_changed:
            s.write(text)
        return sorted(nets_changed)

    def _width(self, net):
        """The width to ask KRT for: the Manager's rule, else the main width the net started with, else its net class."""
        if rule := self.spec.rule(net):
            return rule.min_width_mm
        if pair := self.spec.pair(net):
            return pair.width_mm
        if net in self.board.zone_nets:
            return None
        return self.widths[net][1] if net in self.widths and net not in self.spec.no_width_rule else self.classes.width(net)

    def _neck(self, net):
        rule = self.spec.rule(net)
        return rule.neck_width_mm if rule else None

    def _draw_guide(self, s, net, waypoints):
        layer = next((l for l in (f"User.{i}" for i in range(1, 10)) if f'(layer "{l}")' not in s.board.text), None)
        if not layer:
            raise Rejected("no free User layer for the waypoint guide")
        pads = self.board.pads[net]
        a, z = max(((p, q) for p in pads for q in pads), key=lambda pq: math.dist(pq[0][3:5], pq[1][3:5]))
        if math.dist(a[3:5], waypoints[0]) > math.dist(z[3:5], waypoints[0]):
            a, z = z, a
        pts = [a[3:5], *waypoints, z[3:5]]
        lines = "".join(f'\t(gr_line (start {p[0]:.4f} {p[1]:.4f}) (end {q[0]:.4f} {q[1]:.4f}) (stroke (width 0.1) (type default)) (layer "{layer}"))\n'
                        for p, q in zip(pts, pts[1:]))
        s.write(s.board.text.rstrip()[:-1] + lines + ")\n")
        return layer

    def _scratch(self):
        return _Scratch(self.work)

    def _run(self, s, script, *args):
        out = s.out / s.pcb.name
        out.unlink(missing_ok=True)
        try:
            rc, secs, log = krt(script, s.pcb, out, *args, timeout=self.krt_timeout)
        except subprocess.TimeoutExpired:
            self.ms["krt_ms"] += self.krt_timeout * 1000
            raise Rejected(f"{Path(script).name} timed out after {self.krt_timeout} s")
        self.ms["krt_ms"] += round(secs * 1000)
        if rc or not out.exists():
            if hits := sorted({r for pair in re.findall(r"\b([\w.]+/[\w.]+)", " ".join(re.findall(r"pairs new: ([^;)]*)", log))) for r in pair.split("/")}):
                raise Rejected(f"parts would overlap there, with no free spot nearby: {', '.join(hits)}")
            why = [l for l in log.splitlines() if re.search(r"REFUSED|error|refus", l, re.I) and "JSON" not in l]
            raise Rejected(f"{Path(script).name}: {(why or [log[-300:]])[-1][:400]}")
        # Only the board comes back. KRT's version of the rule files is left behind in the scratch folder.
        s.write(out.read_text())

    def _drc(self, where):
        t = time.monotonic()
        d = drc(where.pcb)
        self.ms["drc_ms"] += round((time.monotonic() - t) * 1000)
        return d

    def _accept(self, s, nets, refs=frozenset(), stripped=()):
        """Check what actually changed against what was allowed, then make the scratch board current."""
        a, b = self.board, s.board
        extra_nets, extra_refs = changed_nets(a, b) - nets, moved(a, b) - refs
        if extra_nets or extra_refs:
            raise Rejected(f"the router changed items outside the request: {sorted(extra_nets)[:5]} {sorted(extra_refs)[:5]}")
        key = lambda c: (c.net, c.kind, tuple(sorted(c.points)), c.mid, c.layer, c.size)
        lost = a.counts() - b.counts() - collections.Counter(map(key, stripped))
        lost = {k[0] for k in lost} & a.zone_nets
        if lost:
            raise Rejected(f"the router removed zone-net copper elsewhere on {sorted(lost)}")
        for n in sorted(changed_nets(a, b)):
            if self.spec.rule(n) or self.spec.pair(n):
                old, now = self.spec.violations(a, n), self.spec.violations(b, n)
                if (len(now), round(sum(v[0] for v in now), 2)) > (len(old), round(sum(v[0] for v in old), 2)):
                    raise Rejected("; ".join(v[1] for v in now[:3]))
            elif n in a.zone_nets or n in self.spec.no_width_rule:   # the Manager said its width doesn't matter, so KiCad's minimum is enough
                continue
            elif n not in self.widths:   # unrouted at the start, so hold it to its net class
                if (w := self.classes.width(n)) and (now := b.widths(n)) and now[0] < .9 * w:
                    raise Rejected(f"{n} averages {now[0]:.2f} mm wide; its net class asks for {w} mm")
            elif too_narrow(self.widths.get(n), b.widths(n)):
                raise Rejected(f"{n} would be narrowed: (average, main, narrowest tenth) goes from "
                               f"{[round(w, 2) for w in self.widths[n]]} to {[round(w, 2) for w in b.widths(n)]} mm")
        new = b.counts() - a.counts()
        if any(not self.scope.inside(p) for k in new for p in k[2]):
            raise Rejected("the new copper leaves allowed_bbox")
        changed = bool(new or a.counts() - b.counts() or refs)
        delta = {n: {"length_mm": [round(a.length(n), 1), round(b.length(n), 1)], "vias": [a.vias(n), b.vias(n)]}
                 for n in sorted(changed_nets(a, b))}
        self.pcb.write_text(b.text)
        self.board = b
        return {"changed": changed, "nets": delta}


def _turned(pad, centre, angle):
    """A pad's offset from its part's centre after turning the part."""
    dx, dy, a = pad.x - centre[0], pad.y - centre[1], math.radians(angle)
    return dx * math.cos(a) + dy * math.sin(a), -dx * math.sin(a) + dy * math.cos(a)


def _free_spots(b, ref, want, angle, radius, own, classes, scope):
    """Up to TRIES places near `want` where the part touches no other part, no track that stays and no board edge, nearest first and 1 mm apart."""
    x, y = b.poses[ref][:2]
    pads = []
    for p in (p for ps in [*b.pads.values(), b.loose] for p in ps if p.ref == ref):
        dx, dy = _turned(p, (x, y), angle)
        pads.append(p._replace(x=want[0] + dx, y=want[1] + dy, angle=p.angle + angle))
    reach = radius + max(math.dist(want, p[3:5]) + math.hypot(p.w, p.h) / 2 for p in pads) + 1
    side = {l for p in pads for l in p.layers}
    tracks = [(c, c.size / 2, classes.clearance(c.net)) for c in b.copper if c.net not in own and (c.kind == "via" or c.layer in side or "*.Cu" in side)
              and point_to_track(want, c) < reach]
    for q in (q for ps in [*b.pads.values(), b.loose] for q in ps if q.ref != ref and math.dist(want, q[3:5]) < reach + math.hypot(q.w, q.h) / 2 and (side & {*q.layers} or "*.Cu" in side or "*.Cu" in q.layers)):
        a, half = math.radians(q.angle), min(q.w, q.h) / 2   # a pad as a thick track along its long side
        (u, v), long = ((math.cos(a), -math.sin(a)) if q.w >= q.h else (math.sin(a), math.cos(a))), abs(q.w - q.h) / 2
        tracks.append((Copper(None, q.net, "pad", ((q.x - u * long, q.y - v * long), (q.x + u * long, q.y + v * long)), None, None, 0, False), half, classes.clearance(q.net or "")))
    edge = [uv for way in outline(b) for uv in zip(way, way[1:])]
    tracks += [(Copper(None, "", "edge", uv, None, None, 0, False), 0, .2) for uv in edge]
    beyond = lambda at: sum((v > at[1]) != (n > at[1]) and at[0] < u + (at[1] - v) * (m - u) / (n - v) for (u, v), (m, n) in edge) % 2   # edges crossed on the way out
    yard = b.yards.get(ref)
    if yard:
        dx, dy = _turned(yard, (x, y), angle)
        yard = yard._replace(x=want[0] + dx, y=want[1] + dy, angle=yard.angle + angle)
        others = [o for r, o in b.yards.items() if r != ref and o.layers == yard.layers]
    steps = [i * .25 for i in range(-round(radius / .25), round(radius / .25) + 1)]
    out = []
    for dx, dy in sorted(((u, v) for u in steps for v in steps if math.hypot(u, v) <= radius), key=lambda d: math.hypot(*d)):
        at = (want[0] + dx, want[1] + dy)
        if any(math.dist(at, o) < 1 for o in out):
            continue
        if yard and any(overlap(yard._replace(x=yard.x + dx, y=yard.y + dy), o) for o in others):
            continue
        here = [p._replace(x=p.x + dx, y=p.y + dy) for p in pads]
        if beyond(at) != beyond((x, y)) or not all(scope.inside((p.x, p.y)) for p in here):
            continue
        if all(c.net == p.net and c.kind not in ("pad", "edge") or pad_to_track(p, c) >= half + .8 * max(gap, classes.clearance(p.net or "")) for p in here for c, half, gap in tracks):
            out.append(at)
            if len(out) == TRIES:
                break
    return out


def _on_tracks(b, ref, own, classes):
    """Nets whose tracks or vias are clearly too close to this part's pads. `own` is being rerouted.
    ponytail: pads count as rectangles and the limit is 80% of the net class clearance, so near misses are left to KiCad."""
    pads = [p for ps in [*b.pads.values(), b.loose] for p in ps if p.ref == ref]
    return sorted({c.net for c in b.copper for p in pads if c.net != p.net and c.net not in own
                   and (c.kind == "via" or c.layer in p.layers or "*.Cu" in p.layers) and pad_to_track(p, c) < c.size / 2 + .8 * max(classes.clearance(c.net), classes.clearance(p.net or ""))})


def _grouped(items, key):
    out = collections.defaultdict(list)
    for i in items:
        out[key(i)].append(i)
    return out


@contextlib.contextmanager
def _min_width(pcb, width):
    """Raise the minimum track width in a scratch project for one routing call, so KRT stops necking at the rule's limit."""
    pro = Path(pcb).with_suffix(".kicad_pro")
    if not width:
        yield
        return
    old = pro.read_text()
    data = json.loads(old)
    data.setdefault("board", {}).setdefault("design_settings", {}).setdefault("rules", {})["min_track_width"] = width
    pro.write_text(json.dumps(data))
    try:
        yield
    finally:
        pro.write_text(old)


def too_narrow(old, new):
    """The average catches general narrowing; the narrowest tenth catches one long thin stretch."""
    return bool(old and new) and (new[0] < .9 * min(old[:2]) or new[2] < .9 * old[2])


def _without_layer(text, layer):
    """Remove the guide lines. The layer was unused before they were drawn, so nothing else is on it."""
    for start, end in reversed(list(top_blocks(text))):
        block = text[start:end]
        if block.startswith("(gr_line") and f'(layer "{layer}")' in block:
            text = text[:start] + text[end:]
    return text


class _Scratch:
    """A throwaway project copy. Anything raised inside the `with` block leaves the real board untouched."""

    def __init__(self, work):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "out"
        self.out.mkdir()
        self.pcb = copy_project(work, Path(self.tmp.name) / "in")
        self.board = Board(self.pcb)

    def write(self, text):
        self.pcb.write_text(text)
        self.board = Board(self.pcb)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.tmp.cleanup()
