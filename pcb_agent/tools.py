"""Edit tools. Every edit is atomic: it is built and verified on a scratch copy, then replaces the board."""
import collections
import contextlib
import copy
import functools
import itertools
import json
import math
import re
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from .board import RAIL_PADS, Board, Copper, changed_nets, inside, key as _key, moved, overlap, pad_to_track, point_to_track, segments_cross as _segments_cross, top_blocks, track_length
from .evaluate import drc, errors, open_nets
from .krt import krt, pattern
from .project import board_file, copy_project
from .spec import APART_FREE, Classes, Spec, _touch, clear_of


class Rejected(Exception):
    """The edit was refused and the board is unchanged."""


def _schema(description, required, **properties):
    return {"description": description, "parameters": {"type": "object", "properties": properties, "required": required}}


SNAP_MM, NEAR_MM = 3, 7   # how far from the requested spot a part may end up: a plain move, and place_near
GRID_MM = .25   # place_layout's fallback radius
ORDER_STEPS = 2000   # partial orders to look at when several parts move together
TRIES = 3   # free-looking spots to try before giving up
# ponytail: off (0): in the replays of 2026-12-17 it never helped, cost up to 80 s a move and once made a board 9 mm worse; delete if it stays off
STUB_MM = 2   # less track than this on a net is a stub, not a route
TAP_MM = 3   # how far a zone pad's own track may reach for copper of its net
WALL_MM = .4   # a track this near an open pad of a pour may be what walls it in
NECK_TAPER_MM = .5   # KRT's step from neck to full width; the width rule counts it as part of the neck
AVOID_COST = 10   # layer cost multiplier behind avoid_layer
MOVE_VIA_COST = 20   # default via cost (mm of track) when routing after placement moves
RAILS_LAST = True   # route shared rails after the other nets, not first: better in both group replays on interface-near, the same in four others
SIDES = {"N": (0, -1), "S": (0, 1), "E": (1, 0), "W": (-1, 0)}
_NUM, _STR = {"type": "number"}, {"type": "string"}
_ANGLE = {**_NUM, "description": "Final angle in deg."}
_SIDE = {**_STR, "description": "Preferred pad side: N, S, E, or W."}
_ROUTE = {"type": "boolean", "description": "true (default, preferred): route moved parts now; false: only when chaining separate moves before routing."}
_VIA = {**_NUM, "description": "Via cost in mm (0-1000, default 7.5)."}
_LAYERS = {"type": "object", "additionalProperties": _NUM, "description": "Cost multiplier per layer; -1 forbids."}
_AVOID = {**_STR, "description": "Layer to avoid, e.g. B.Cu."}
# What a model is told about each tool, and what its arguments are checked against.
SCHEMAS = {
    "reroute_net": _schema("Reroute one signal net, or reconnect open zone pads.", ["net"], net=_STR,
                           via_cost=_VIA, layer_costs=_LAYERS, avoid_layer=_AVOID,
                           waypoints={"type": "array", "items": {"type": "array", "items": _NUM, "minItems": 2, "maxItems": 2}, "description": "Guide points [x, y] in mm."}),
    "reroute_nets": _schema("Reroute nets in order as one edit; list target net before blockers, shared rails last.", ["nets"],
                            nets={"type": "array", "items": _STR, "minItems": 1}, via_cost=_VIA, layer_costs=_LAYERS, avoid_layer=_AVOID),
    "rip_up_nets": _schema("Remove tracks of these signal nets.", ["nets"], nets={"type": "array", "items": _STR}),
    "place_near": _schema("Place part near a connected pad; auto-rotated unless angle given.", ["ref", "pad"], ref=_STR,
                          pad={**_STR, "description": "Target pad, e.g. U1.21."}, angle=_ANGLE, side=_SIDE, route=_ROUTE),
    "place_at": _schema("Place part centre at x, y mm (snaps within 3 mm if blocked).", ["ref", "x", "y"],
                        ref=_STR, x=_NUM, y=_NUM, angle=_ANGLE, route=_ROUTE),
    "place_group": _schema("Move 2-6 parts together (lifted together so they can swap) using pad or x/y.", ["moves"],
                           moves={"type": "array", "minItems": 2, "maxItems": 6, "items": {"type": "object", "required": ["ref"], "properties": dict(
                               ref=_STR, pad={**_STR, "description": "Target pad on an unmoved part."}, x=_NUM, y=_NUM, angle=_ANGLE, side=_SIDE)}}, route=_ROUTE),
    "place_layout": _schema("Put parts at exact x, y and angle as one edit (no snapping), then route them.", ["moves"],
                            moves={"type": "array", "minItems": 1, "items": {"type": "object", "required": ["ref", "x", "y", "angle"], "properties": dict(ref=_STR, x=_NUM, y=_NUM, angle=_ANGLE)}}, route=_ROUTE),
    "move_component": _schema("Shift part by dx, dy mm (snaps within 3 mm).", ["ref", "dx", "dy"], ref=_STR, dx=_NUM, dy=_NUM, route=_ROUTE),
    "rotate_component": _schema("Rotate part by angle deg.", ["ref", "angle"], ref=_STR, angle=_NUM, route=_ROUTE),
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
        self._last_incomplete = set()

    def reload(self):
        self.board = Board(self.pcb)

    def call(self, name, args):
        if name not in SCHEMAS:
            raise Rejected(f"unknown tool {name!r}")
        args = {k: [{a: b for a, b in i.items() if b is not None} if isinstance(i, dict) else i for i in v] if isinstance(v, list) else v
                for k, v in args.items() if v is not None}   # models often send null for "not given"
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
                    pads=[f"{p.ref}.{p.name} ({p.x:.1f},{p.y:.1f}) {'/'.join(l for l in p.layers if l.endswith('.Cu'))}" for p in pads[:limit]],
                    track_mm_by_layer={l: round(v, 1) for l, v in layers.items()},
                    vias_at=[[round(c.points[0][0], 1), round(c.points[0][1], 1)] for c in mine if c.kind == "via"][:limit],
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

    def corridor_parts(self, net, gap=0.3):
        """Movable parts whose courtyard or pads lie within `gap` mm of the net's MST corridor."""
        b, pads, found = self.board, self.board.pads[net], {}
        movable = [r for r in b.poses if self.scope.can_move(r)]
        if not movable or len(pads) < 2:
            return []
        movable_set = set(movable)
        pads_by_ref = collections.defaultdict(list)
        for ps in [*b.pads.values(), b.loose]:
            for o in ps:
                if o.ref in movable_set:
                    pads_by_ref[o.ref].append(o)
        joined, todo = pads[:1], list(pads[1:])
        while todo:
            p, q = min(((p, q) for p in joined for q in todo), key=lambda pq: math.dist(pq[0][3:5], pq[1][3:5]))
            joined.append(q)
            todo.remove(q)
            same = [l for l in p.layers if l in q.layers or "*.Cu" in q.layers]
            on = lambda layers: not same or "*.Cu" in same or "*.Cu" in layers or bool({*same} & {*layers})
            seg = Copper(None, "", "segment", ((p.x, p.y), (q.x, q.y)), None, None, 0, False)
            hits = []
            for ref in movable:
                if ref in {p.ref, q.ref} or ref in found:
                    continue
                yard = b.yards.get(ref)
                if (yard and on(yard.layers) and pad_to_track(yard, seg) <= gap) or any(
                    on(o.layers) and pad_to_track(o, seg) <= gap for o in pads_by_ref[ref]
                ):
                    hits.append((math.dist((p.x, p.y), b.poses[ref][:2]), ref))
            for _, ref in sorted(hits):
                found[ref] = None
                if len(found) >= 5:
                    return list(found)
        return list(found)

    def crossings(self, limit=6):
        """Pairs of movable parts whose primary non-rail signal connections cross in 2D on overlapping layers."""
        b = self.board
        refs = list(self.scope.allowed_refs) if self.scope.allowed_refs is not None else [r for r in b.poses if self.scope.can_move(r)]
        conns = []
        for ref in refs:
            if ref not in b.poses:
                continue
            for n in sorted(b.nets_of(ref) - b.zone_nets):
                if not 2 <= len(b.pads[n]) <= RAIL_PADS:
                    continue
                mine = [p for p in b.pads[n] if p.ref == ref]
                others = [p for p in b.pads[n] if p.ref != ref]
                fixed_others = [p for p in others if not self.scope.can_move(p.ref)] or others
                pairs = [(p, q) for p in mine for q in fixed_others if _cu_overlap(p.layers, q.layers)]
                if not pairs and fixed_others is not others:
                    pairs = [(p, q) for p in mine for q in others if _cu_overlap(p.layers, q.layers)]
                if pairs:
                    p, q = min(pairs, key=lambda pq: math.dist(pq[0][3:5], pq[1][3:5]))
                    conns.append((ref, p, q, n, _shared_cu(p.layers, q.layers)))
        out, seen = [], set()
        for (r1, p1, q1, n1, l1), (r2, p2, q2, n2, l2) in itertools.combinations(conns, 2):
            if r1 == r2 or n1 == n2 or not _cu_overlap(l1, l2):
                continue
            pair_key = tuple(sorted(((r1, n1), (r2, n2))))
            if pair_key in seen:
                continue
            pts = ((p1.x, p1.y), (q1.x, q1.y), (p2.x, p2.y), (q2.x, q2.y))
            if any(math.dist(u, v) <= 0.05 for u, v in itertools.combinations(pts, 2)):
                continue
            if _segments_cross(*pts):
                seen.add(pair_key)
                out.append({"a": r1, "net_a": n1, "b": r2, "net_b": n2})
                if len(out) >= limit:
                    break
        return out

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

    def reroute_net(self, net, layer_costs=None, via_cost=None, waypoints=None, avoid_layer=None):
        """via_cost is in mm of track. layer_costs maps copper layer names to multipliers; -1 forbids a layer."""
        nets = [net] + ([p] if (p := self._partner(net)) else [])
        options = self._costs(via_cost, layer_costs, avoid_layer)
        if net not in self.board.zone_nets or not any(self.scope.can_move(p.ref) for p in self.board.pads[net]):   # a part that may move may have its pour pads rejoined
            self._routable(nets)
        if net in self.board.zone_nets:
            if options or waypoints:
                raise Rejected("a zone net can only have its open pads reconnected, so it takes no options")
            with self._scratch() as s:
                left = self._join(s, net)
                plain, walls = s.board.text, self._walls(s.board, left)
                if walls:   # tracks routed before the pour pads were joined can wall one in, as at U3.7 on camera: the pad first, then those nets again
                    s.write(s.board.without([c for c in s.board.copper if c.net in walls]))
                    try:
                        if len(self._join(s, net)) < len(left):
                            self._route(s, walls, "--force-reroute")
                            self._kept(s, walls)
                            return self._accept(s, {net, *walls})
                    except Rejected:
                        pass   # what joining the pad alone gave still stands
                    s.write(plain)
                return self._accept(s, {net})
        if waypoints and len(nets) > 1:
            raise Rejected("waypoints are not supported for differential pairs")
        self._unlocked(nets)
        with self._scratch() as s:
            guide = self._draw_guide(s, net, waypoints) if waypoints else None
            incomplete = self._route(s, nets, "--force-reroute", *options, *(["--guide-corridor", "--guide-corridor-layer", guide] if guide else []))
            if guide:
                s.write(_without_layer(s.board.text, guide))
            self._kept(s, nets)
            result = self._accept(s, set(nets))
        # The router's view of the requested nets only. The DRC at the end of the transaction is what counts.
        result["incomplete"] = incomplete or not all(any(c.net == n for c in self.board.copper) for n in nets)
        if waypoints:
            tracks = [c for c in self.board.copper if c.net == net and c.kind != "via"]
            result["waypoint_miss_mm"] = [round(min((point_to_track(w, c) for c in tracks), default=math.inf), 2) for w in waypoints]
        return result

    def reroute_nets(self, nets, via_cost=None, layer_costs=None, avoid_layer=None):
        """Rip up all of them first, so an earlier net can use the space of a later one."""
        self._routable(nets)
        nets = list(dict.fromkeys(m for n in nets for m in (n, self._partner(n)) if m))
        self._routable(nets)
        first = {n: i for i, n in enumerate(self.spec.route_first)}
        nets.sort(key=lambda n: first.get(n, len(first)))   # the spec's route_first wins over the order asked for
        if zone := sorted(set(nets) & self.board.zone_nets):
            raise Rejected(f"zone nets are never ripped up: {zone}")
        options = self._costs(via_cost, layer_costs, avoid_layer)
        with self._scratch() as s:
            s.write(s.board.without(self._unlocked(nets)))
            incomplete = False
            kind = lambda n: (self._width(n), self._neck(n), self._partner(n) in nets)
            for _, run in itertools.groupby(nets, kind):   # one router call per run of nets with the same width
                incomplete |= self._route(s, list(run), "--ordering", "original", *options)
            self._kept(s, nets)
            result = self._accept(s, set(nets))
        result["incomplete"] = incomplete or not all(any(c.net == n for c in self.board.copper) for n in nets)
        return result

    def _kept(self, s, nets):
        """A routed net that the router left with no track at all would only be worse: refuse the edit instead.
        ponytail: a net with under STUB_MM of track may lose it, because that is a dead stub on an open net; count connections if this misjudges."""
        if lost := [n for n in nets if self.board.length(n) > STUB_MM and not s.board.length(n)]:
            raise Rejected(f"the router could not reconnect {', '.join(lost)}; the board is unchanged")

    def _costs(self, via_cost, layer_costs, avoid_layer=None):
        if avoid_layer:
            layer_costs = {**(layer_costs or {}), avoid_layer: AVOID_COST}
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
        return self._pose(ref, *self._at(ref, x, y, angle), route)

    def place_near(self, ref, pad, angle=None, route=True, side=None):
        return self._pose(ref, *self._near(ref, pad, angle), route, NEAR_MM, _parse_side(side), self._radial(ref, pad, angle))

    def place_group(self, moves, route=True):
        refs = [m["ref"] for m in moves]
        if len(set(refs)) < len(refs):
            raise Rejected("each part may be named only once")
        plan = []
        for m in moves:
            if "pad" in m:
                if m["pad"].rsplit(".", 1)[0] in refs:
                    raise Rejected(f"{m['pad']} is on a part that moves too; give a pad of a part that stays")
                plan.append((m["ref"], *self._near(m["ref"], m["pad"], m.get("angle")), NEAR_MM, _parse_side(m.get("side")),
                             self._radial(m["ref"], m["pad"], m.get("angle"))))
            elif "x" in m and "y" in m:
                plan.append((m["ref"], *self._at(m["ref"], m["x"], m["y"], m.get("angle")), SNAP_MM, None, None))
            else:
                raise Rejected(f"the move of {m['ref']} needs a pad, or x and y")
        plan = [m for m in plan if m[1] or m[2] or m[3] % 360]   # a part already there just stays
        if not plan:
            raise Rejected("every part is already there")
        result = self._poses(plan, route)
        return {**result, "order": list(result["now_at"])} if len(plan) > 1 else result   # the order used

    def place_layout(self, moves, route=True):
        """A layout from a search that already checked every spot: parts go exactly there, radius 0, and parts already there stay."""
        plan = [(m["ref"], *self._at(m["ref"], m["x"], m["y"], m["angle"]), 0) for m in moves]
        lift = [m["ref"] for m in moves]   # parts that stay put still have their tracks lifted, as the search did
        plan = [m for m in plan if math.hypot(m[1], m[2]) >= .05 or round(m[3]) % 360]
        if not plan:
            raise Rejected("every part is already there")
        try:   # a whole layout is judged by the score: a net it leaves open counts there, so it is not refused
            return self._poses(plan, route, keep_all=False, lift=lift)
        except Rejected as e:   # the search lifted the zone stubs of block parts that stay put here; a quarter millimetre clears them
            if not str(e).startswith("no free spot"):
                raise
            return self._poses([(*m[:4], GRID_MM) for m in plan], route, keep_all=False, lift=lift)

    def _at(self, ref, x, y, angle):
        if ref not in self.board.poses:
            raise Rejected(f"unknown part {ref!r}")
        x0, y0, rot, _ = self.board.poses[ref]
        return x - x0, y - y0, 0 if angle is None else angle - rot

    def _near_context(self, ref, pad):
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
        linked = [p for p in own.values() if fixed.get(p.net)]
        real_signal = [p for p in linked if len(b.pads[p.net]) <= RAIL_PADS]
        zone_pads = [p for p in own.values() if p.net in b.zone_nets]
        if real_signal:
            signal = real_signal
            out_pads = [p for p in linked if p not in real_signal] + zone_pads
        else:
            signal = []
            out_pads = zone_pads
        return there, x0, y0, rot, own, mine, fixed, real_signal, signal, out_pads

    def _near(self, ref, pad, angle):
        """The move that puts the part's pad on the given net next to that pad: (dx, dy, turn)."""
        b = self.board
        there, x0, y0, rot, own, mine, fixed, real_signal, signal, out_pads = self._near_context(ref, pad)
        if len(real_signal) >= 2:
            others_sig = [p for p in real_signal if p != mine]
            other_target = min((q for p in others_sig for q in fixed[p.net]), key=lambda q: math.dist((there.x, there.y), (q.x, q.y)))
            mx, my = (there.x + other_target.x) / 2, (there.y + other_target.y) / 2
            d = math.dist((there.x, there.y), (mx, my))
            if d > 2.5:
                s = 2.5 / d
                bx, by = there.x + (mx - there.x) * s, there.y + (my - there.y) * s
            else:
                bx, by = mx, my

            def bridge_reach(turn):
                at = {p.name: (bx + dx, by + dy) for p in own.values() for dx, dy in [_turned(p, (x0, y0), turn)]}
                far = sum(min(math.dist(at[p.name], q[3:5]) for q in fixed[p.net]) for p in real_signal)
                return round(far, 2), turn
            turn = min((0, 90, 180, 270), key=bridge_reach) if angle is None else angle - rot
            return bx - x0, by - y0, turn

        def centre(turn):   # where the part's centre goes when its pad lands on the target pad
            dx, dy = _turned(mine, (x0, y0), turn) if mine else (0, 0)
            return there.x - dx, there.y - dy

        hub = b.poses[there.ref][:2]

        def reach(turn):   # distance to its signal connections; then rail/zone pads facing away from the target's part, then the whole part pointing away
            cx, cy = centre(turn)
            at = {p.name: (cx + dx, cy + dy) for p in own.values() for dx, dy in [_turned(p, (x0, y0), turn)]}
            far = sum(min(math.dist(at[p.name], q[3:5]) for q in fixed[p.net]) for p in signal)
            out = sum(math.dist(at[p.name], hub) for p in out_pads)
            return round(far, 2), -round(out, 2), -round(math.dist((cx, cy), hub), 2), turn
        turn = min((0, 90, 180, 270), key=reach) if angle is None else angle - rot
        x, y = centre(turn)
        return x - x0, y - y0, turn

    def _radial(self, ref, pad, angle):
        """Radial orientation table per landing side for 0/1-signal parts when angle is unconstrained."""
        if angle is not None:
            return None
        there, x0, y0, _, own, _, _, real_signal, signal, out_pads = self._near_context(ref, pad)
        if len(real_signal) > 1:
            return None
        distinct = len({(round(p.x, 3), round(p.y, 3)) for p in own.values()}) > 1 or any(math.hypot(p.x - x0, p.y - y0) > 0.05 for p in own.values())
        if not distinct:
            return None
        return _radial_map(self.board, ref, there, own, signal, out_pads)

    def rotate_component(self, ref, angle, route=True):
        return self._pose(ref, 0, 0, angle, route)

    # --- shared steps ---

    def _pose(self, ref, dx, dy, angle, route, radius=SNAP_MM, side=None, radial=None):
        return self._poses([(ref, dx, dy, angle, radius, side, radial)], route)

    def _poses(self, moves, route, keep_all=True, lift=()):
        """Move parts as one edit: (ref, dx, dy, turn, radius[, side[, radial]]) each. All their tracks are lifted first, and a part that has not moved yet
        is left out of the search for the others' free spots, so parts can swap places. Then their nets are routed together."""
        b, refs, one = self.board, [m[0] for m in moves], len(moves) == 1
        for m in moves:
            ref, dx, dy, angle, *_ = m
            if ref not in b.poses:
                raise Rejected(f"unknown part {ref!r}")
            if not self.scope.can_move(ref):
                raise Rejected(f"{ref} may not be moved")
            if not (dx or dy or angle % 360):
                raise Rejected("the move is zero")
        nets = set().union(*map(b.nets_of, [*refs, *lift]))
        zone = nets & b.zone_nets
        signal = {n for n in nets - zone if len(b.pads[n]) > 1 or any(c.net == n for c in b.copper)}   # an unconnected pin has nothing to route
        signal |= {p for n in signal if (p := self._partner(n))}
        if signal:
            self._routable(signal)
        stripped = b.local_zone_copper(*{*refs, *lift})
        with self._scratch() as s:
            base = b.without(self._unlocked(signal) + stripped)
            s.write(base)
            if not one:   # the first part placed may take the spot a later one needs
                moves = self._order(s.board, moves, signal)
                refs = [m[0] for m in moves]
            if one or not self._place_batch(s, moves, signal, refs):
                d, base = self._place_seq(s, base, moves, signal, refs, one)
            if not one:
                d = self._hits(s, refs)
            # Fanout pour-pad taps before signal routing so signal traces do not box in decoupling pads.
            untapped = self._tap_all(s, [p for p in _open_pads(d, zone) if p[2] in refs])
            if route:
                placed = s.board.text
                try:
                    incomplete = self._route(s, sorted(signal), "--via-cost", round(MOVE_VIA_COST * 10))
                except Rejected:
                    s.write(placed)
                    incomplete = self._route(s, sorted(signal))
                else:
                    lost = sum(self.board.length(n) > STUB_MM and not s.board.length(n) for n in signal)
                    if incomplete or lost:
                        tried = s.board.text
                        retry_nets = sorted((self._last_incomplete & signal) | {n for n in signal if self.board.length(n) > STUB_MM and not s.board.length(n)})
                        done = False
                        if 0 < len(retry_nets) < len(signal):
                            s.write(s.board.without([c for c in s.board.copper if c.net in retry_nets and not c.locked]))
                            fb_inc = self._route(s, retry_nets)
                            fb_lost = sum(self.board.length(n) > STUB_MM and not s.board.length(n) for n in signal)
                            if (fb_lost, fb_inc) < (lost, incomplete):
                                incomplete, done = fb_inc, True
                        if not done:
                            s.write(placed)
                            fb_inc = self._route(s, sorted(signal))
                            fb_lost = sum(self.board.length(n) > STUB_MM and not s.board.length(n) for n in signal)
                            if (fb_lost, fb_inc) < (lost, incomplete):
                                incomplete = fb_inc
                            else:
                                s.write(tried)
            else:
                incomplete = False
            # A zone pad left open gets its own via to the pour. KRT is not used for it, because it reworks the whole net, all over the board.
            # Zone pads are always reconnected: the scope seldom lets a policy do that itself.
            # The DRC at the end of the transaction counts what is open. Until then, go by the router's own report.
            still = sorted(signal) if incomplete else []
            if untapped and self._mend(s, untapped):
                still += sorted({n for n, *_ in untapped})   # left open rather than refusing the move
            if route and keep_all:
                self._kept(s, sorted(signal))
            result = self._accept(s, nets | signal, set(refs), stripped)
        still += [n for n in sorted(signal) if n not in still and len(self.board.pads[n]) > 1 and not self.board.length(n)]
        at = {r: [*self.board.poses[r][:2], self.board.poses[r][2]] for r in refs}
        return {**result, "now_at": at[refs[0]] if one else at, "maybe_open": still, "was_at": {r: list(b.poses[r][:2]) for r in refs}}

    def _place_batch(self, s, moves, signal, refs):
        """Try placing all group parts in one place_pose.py call. Returns True if applied, False to fall back sequentially."""
        b, placed, chosen = self.board, (), []
        base = s.board.text
        for i, m in enumerate(moves):
            ref, dx, dy, angle, radius, *rest = m
            side = rest[0] if len(rest) > 0 else None
            radial = rest[1] if len(rest) > 1 else None
            x, y, rot, _ = b.poses[ref]
            spots = _free_spots(s.board, ref, (x + dx, y + dy), angle, radius, signal, self.classes, self.scope,
                                set(refs) - {ref}, placed=placed, side=side, radial=radial)   # s.board has every part at its old place still
            spots = [q for q in spots if _spot_turn(q, angle, radial) % 360 or math.dist(q, (x, y)) >= .05]
            if not spots:
                return False   # placing them one by one may still find room
            nx, ny = spots[0]
            chosen_turn = _spot_turn((nx, ny), angle, radial)
            chosen.append((ref, nx, ny, chosen_turn, (rot + chosen_turn) % 360))
            placed += ((ref, (nx, ny), chosen_turn),)
        ops = [v for ref, nx, ny, _, final_rot in chosen for v in ("set", ref, round(nx, 4), round(ny, 4), "--rot", final_rot)]
        try:
            self._run(s, "py_placer/place_pose.py", *ops, "--allow-routed", "--force")
            for ref, _, _, chosen_turn, _ in chosen:
                x, y = b.poses[ref][:2]
                if not chosen_turn % 360 and math.dist(s.board.poses[ref][:2], (x, y)) < .05:
                    raise Rejected(f"{ref} is already in the nearest free spot")
                if not self._stays(s.board, ref):
                    raise Rejected(f"{ref} would leave the box parts must stay in")
                if sure := _on_tracks(s.board, ref, signal, self.classes):
                    raise Rejected(f"{ref} would sit on existing tracks of {', '.join(sure[:3])}")
            return True
        except Rejected:
            s.write(base)
            return False

    def _stays(self, b, ref):
        """Whether the part stands where the scope lets it."""
        pads, yard = _shape(b, ref, b.poses[ref][:2], 0)
        return all(self.scope.holds((p.x, p.y)) for p in pads) and clear_of(self.scope.keepout, pads, yard)

    def _place_seq(self, s, base, moves, signal, refs, one):
        """Place parts one by one, trying candidate spots on failure."""
        b, d = self.board, None
        for i, m in enumerate(moves):
            ref, dx, dy, angle, radius, *rest = m
            side = rest[0] if len(rest) > 0 else None
            radial = rest[1] if len(rest) > 1 else None
            x, y, rot, _ = b.poses[ref]
            spots = _free_spots(s.board, ref, (x + dx, y + dy), angle, radius, signal, self.classes, self.scope,
                                set(refs[i + 1:]), side=side, radial=radial)
            spots = [q for q in spots if _spot_turn(q, angle, radial) % 360 or math.dist(q, (x, y)) >= .05]
            if not spots:
                raise Rejected(f"no free spot for {ref} within {radius} mm of there")
            for k, (nx, ny) in enumerate(spots):
                try:
                    s.write(base)
                    chosen_turn = _spot_turn((nx, ny), angle, radial)
                    self._run(s, "py_placer/place_pose.py", "set", ref, round(nx, 4), round(ny, 4), "--rot", (rot + chosen_turn) % 360, "--allow-routed",
                              *(["--snap", "--radius", 1] if one else ["--force"]))
                    to = list(s.board.poses[ref][:2])
                    if not chosen_turn % 360 and math.dist(to, (x, y)) < .05:
                        raise Rejected(f"{ref} is already in the nearest free spot")
                    if not self._stays(s.board, ref):
                        raise Rejected(f"{ref} would leave the box parts must stay in")
                    if sure := _on_tracks(s.board, ref, signal, self.classes):
                        raise Rejected(f"{ref} would sit on existing tracks of {', '.join(sure[:3])}")
                    if one:
                        d = self._hits(s, refs)
                    break
                except Rejected:
                    if k == len(spots) - 1:
                        raise
            base = s.board.text
        return d, base

    def _join(self, s, net):
        """Join a pour net's open pads to it; the pads still open. Taps first: a signal routed after the parts were placed can cut a pad off from its pour,
        and KRT may then miss it (U2.8 on acoustic-power) where a short track to a new via joins it, in seconds."""
        d = self._drc(s)
        if any([self._tap(s, *p) for p in _open_pads(d, {net})]):
            d = self._drc(s)
        if net in open_nets(d):
            before = s.board
            self._rejoin(s, net)
            gone = before.counts() - s.board.counts()
            if back := [before.text[slice(*c.span)] for c in before.copper if c.net in before.zone_nets and _key(c) in gone]:   # KRT also clears stubs elsewhere on the net
                s.write(s.board.text.rstrip()[:-1] + "\n".join(back) + ")\n")
            d = self._drc(s)
        return _open_pads(d, {net})

    def _walls(self, b, pads):
        """The block's signal nets with copper beside these open pads."""
        at = [p for net, name, ref in pads for p in b.pads[net] if (p.ref, p.name) == (ref, name)]
        return sorted({c.net for c in b.copper if self.scope.can_route(c.net) and c.net not in b.zone_nets and not self._partner(c.net)
                       and any(point_to_track(p[3:5], c) < c.size / 2 + math.hypot(p.w, p.h) / 2 + WALL_MM for p in at)}
                      - {c.net for c in b.copper if c.locked})

    def _rejoin(self, s, net):
        """Let KRT reconnect a pour net's open pads, and keep only the new copper that does so. On acoustic-power it joined U4's output with 8 mm,
        partly through the ground plane, and added a 20 mm detour elsewhere that joined nothing; the score doesn't count pour nets, so nothing objected.
        No new track on an inner layer that is only other nets' plane, and all as wide as
        most of the net, where that fits. True if KRT left the net incomplete or copper was dropped at the fence."""
        before = s.board
        ours, theirs = ({l for n, layers, _ in before.pours for l in layers if (n == net) == mine} for mine in (True, False))
        planes = {l: -1 for l in self.layers() if l not in ("F.Cu", "B.Cu") and l in theirs - ours}
        incomplete = self._route(s, [net], *self._costs(None, planes))
        far = self._fence(s, before)
        # KRT picks up to .8 mm here, but asked for a thin track it calls the net joined and adds nothing. So its new tracks are set afterwards
        # to the width most of the net had at the start: U4's output feeds all of +1V8, which is mostly .3 mm wide though its class says .2.
        w = self._width(net) or (self.widths.get(net) or (0, 0))[1] or self.classes.width(net)

        def resize(which):
            new, text = s.board.counts() - before.counts(), s.board.text
            for c in sorted((c for c in s.board.copper if _key(c) in new and c.kind != "via" and w and which(c.size)), key=lambda c: -c.span[0]):
                a, z = c.span
                text = text[:a] + re.sub(r"\(width [\d.]+\)", f"(width {w})", text[a:z]) + text[z:]
            changed = text != s.board.text
            s.write(text)
            return changed
        resize(lambda size: size > w)
        new = s.board.counts() - before.counts()
        todo, groups = [c for c in s.board.copper if _key(c) in new], []
        while todo:
            group = front = [todo.pop()]
            while front:
                front = [o for o in todo if any(_touch(c, o) for c in front)]
                todo = [o for o in todo if o not in front]
                group = group + front
            groups.append({_key(c) for c in group})
        count = lambda d: (len(d["unconnected_items"]), sum(errors(d).values()))
        now = count(self._drc(s)) if groups else None
        # ponytail: drops whole connected groups, halving a set the board needs, so a detour that hangs on a needed piece stays; try single tracks if that shows up
        todo = [half for half in (groups[::2], groups[1::2]) if half]
        while todo:
            some, text = todo.pop(), s.board.text
            s.write(s.board.without([c for c in s.board.copper if any(_key(c) in g for g in some)]))
            if any(a > b for a, b in zip(count(self._drc(s)), now)):
                s.write(text)
                todo += [half for half in (some[::2], some[1::2]) if half] if len(some) > 1 else []
        text = s.board.text
        if resize(lambda size: size < w) and any(a > b for a, b in zip(count(self._drc(s)), now)):   # what stays and was drawn thinner is widened, where it fits
            s.write(text)
        return bool(incomplete or far)

    def _fence(self, s, before):
        """Drop the copper added since `before` that leaves allowed_bbox: KRT also tidies the net far away. What was dropped."""
        new = s.board.counts() - before.counts()
        if far := [c for c in s.board.copper if _key(c) in new and not all(map(self.scope.inside, c.points))]:
            s.write(s.board.without(far))
        return far

    def _mend(self, s, pads):
        """Let KRT route the nets of open zone pads (net, pad, ref) that no tap could join. KRT reworks the whole net, so its work counts only if
        it removes no zone copper, and _rejoin keeps only what joins something. True if any of the pads stays open."""
        before = s.board
        nets = sorted({n for n, *_ in pads})
        still = any([self._rejoin(s, n) for n in nets])
        lost = before.counts() - s.board.counts()
        if still:   # KRT's word, or copper dropped at the fence
            d = self._drc(s)
            still = any(_open_pad(d, *p) for p in pads)
        if any(k[0] in before.zone_nets for k in lost):   # what is left of the new copper joins something, so it stays even if a pad is still open
            s.write(before.text)
            still = True
        return still

    def _tap_all(self, s, pads):
        """_tap for each of these (net, pad, ref), with one DRC when every pad's first choice holds, which is just what _tap would draw one by one.
        If the taps bring a new error, all go and _tap does them one by one; if some pads only stay open, just theirs go. The pads no tap could join."""
        start, b, taps, redo = s.board.text, copy.copy(s.board), {}, pads
        for p in pads if len(pads) > 1 else ():   # each sees the ones before it, so they keep clear of each other
            if tap := next(self._taps(b, *p), None):
                taps[p] = tap
                b.copper = [*b.copper, *tap]
        if len(taps) > 1:   # with fewer there is nothing to save
            s.write(self._drawn(start, itertools.chain(*taps.values())))
            d = self._drc(s)
            if not self._tap_errors(d):
                redo, ends = [p for p in pads if p not in taps], set()
                for p, tap in list(taps.items()):   # a tap that ends on one that goes has to go with it
                    if _open_pad(d, *p) or tap[0].points[1] in ends:
                        redo.append(p)
                        ends.update(q for c in taps.pop(p) for q in c.points)
                if not ends:
                    return redo
            else:
                taps = {}
            s.write(self._drawn(start, itertools.chain(*taps.values())))
        return [p for p in redo if not self._tap(s, *p)]

    def _drawn(self, text, taps):
        """The board text with this copper added."""
        return text[:text.rstrip().rfind(")")] + "".join(
            f'\t(via (at {c.points[0][0]} {c.points[0][1]}) (size {c.size}) (drill {self.classes.via(c.net)[1]}) (layers "F.Cu" "B.Cu") (net "{c.net}") (uuid "{uuid.uuid4()}"))\n'
            if c.kind == "via" else
            f'\t(segment (start {c.points[0][0]} {c.points[0][1]}) (end {c.points[1][0]} {c.points[1][1]}) (width {c.size}) (layer "{c.layer}") (net "{c.net}") (uuid "{uuid.uuid4()}"))\n'
            for c in taps) + ")\n"

    def _tap_errors(self, d):
        new = errors(d) - errors(self.known)   # anywhere along the tap, and not errors the board had already
        del new["starved_thermal"]
        return new

    def _tap(self, s, net, name, ref):
        """Join a zone pad to its pour as a designer would: a short track on the pad's layer to copper of the net that is already there,
        or else to one new through via beside the pad, where a pour of the net lies on another layer. True if the DRC then finds the pad joined.
        Any pour net on any number of layers. The track is at least the net class's width, so a power pour gets no thin neck,
        and as wide as most of the net was at the start if that fits: U4's output feeds all of +1V8, which is wider than its class.
        ponytail: straight tracks only, to points within TAP_MM or a via at 8 directions and two distances; at most 2 DRCs a width.
        Pours count by their outline, not their fill, so a via may still land in a gap of the fill: the DRC catches that. No blind or buried vias."""
        start = s.board.text
        for tap in self._taps(s.board, net, name, ref):
            s.write(self._drawn(start, tap))
            d = self._drc(s)
            if not _open_pad(d, net, name, ref) and not self._tap_errors(d):
                return True
        s.write(start)
        return False

    def _taps(self, b, net, name, ref):
        """The taps worth a DRC for this pad, best first: [the track, and the via if it needs one]."""
        return self._taps_at(b, net, next(p for p in b.pads[net] if p.ref == ref and p.name == name))

    def _taps_at(self, b, net, pad, rings=(0, .5), tries=2):
        """`rings`: mm beyond the nearest place for a via beside the pad. `tries`: taps offered for each width."""
        ref = pad.ref
        size, _ = self.classes.via(net)
        least, gap = self.classes.width(net) or .25, self.classes.clearance(net)
        layer = next((l for l in pad.layers if l.endswith(".Cu") and l != "*.Cu"), "F.Cu")
        reach = math.hypot(pad.w, pad.h) / 2
        under = [pts for n, layers, pts in b.pours if n == net and set(layers) - {layer}]   # what a new via could reach
        ring = [(v, True) for r in (reach + size / 2 + gap + more for more in rings) for a in (math.radians(k * 45 + pad.angle) for k in range(8))
                for v in [(pad.x + r * math.cos(a), pad.y + r * math.sin(a))] if any(inside(v, pts) for pts in under)]
        there = [(q, False) for c in b.copper if c.net == net and (c.kind == "via" or c.layer == layer) for q in c.points
                 if reach < math.dist(q, pad[3:5]) < TAP_MM and not any(o.ref == ref and o.covers(q) for o in b.pads[net])]
        others = [p for ps in [*b.pads.values(), b.loose] for p in ps if p.net != net]
        on = lambda p: layer in p.layers or "*.Cu" in p.layers
        # The part's own pads count too, or a track straight across the next pin (U3.7 to C4 on camera) uses up the tries. A fine pitch may be tighter than the gap.
        here = Copper(None, net, "via", (pad[3:5],), None, None, 0, False)
        rooms = [(p, min(gap, pad_to_track(p, here) - min(pad.w, pad.h) / 2) if p.ref == ref else gap) for p in others]

        def clear(v, via, w):
            line = Copper(None, net, "segment", (pad[3:5], v), None, layer, w, False)
            n = max(2, math.ceil(math.dist(v, pad[3:5]) / .1))
            along = [(pad.x + (v[0] - pad.x) * i / n, pad.y + (v[1] - pad.y) * i / n) for i in range(n + 1)]
            if not self.scope.inside(v) or any(on(p) and pad_to_track(p, line) < w / 2 + room for p, room in rooms):
                return False
            if any(c.net != net and (c.kind == "via" or c.layer == layer) and point_to_track(q, c) < c.size / 2 + w / 2 + max(gap, self.classes.clearance(c.net))
                   for c in b.copper for q in along):
                return False
            return not via or self._via_fits(b, net, v, others)
        spots = sorted(ring + there, key=lambda m: (m[1], math.dist(m[0], pad[3:5])))
        for w, v, via in (m for w in sorted({least, max(least, (self.widths.get(net) or (0, 0))[1])}, reverse=True)
                          for m in [(w, *m) for m in spots if clear(*m, w)][:tries]):
            v = tuple(round(c, 4) for c in v)
            yield [Copper(None, net, "segment", (pad[3:5], v), None, layer, w, False), *([Copper(None, net, "via", (v,), None, None, size, False)] if via else [])]

    def _via_fits(self, b, net, v, others):
        """Whether a via of `net` at v keeps clear of the board's edge, other nets' copper and the pads in `others`."""
        (size, _), gap = self.classes.via(net), self.classes.clearance(net)
        hole = Copper(None, net, "via", (v,), None, None, size, False)
        return (all(point_to_track(v, e) > size / 2 + .3 for e in self._edges(b))
                and not any(c.net != net and point_to_track(v, c) < c.size / 2 + size / 2 + max(gap, self.classes.clearance(c.net)) for c in b.copper)
                and all(pad_to_track(p, hole) >= size / 2 + gap for p in others))

    def _edges(self, b):
        return [Copper(None, "", "edge", uv, None, None, 0, False) for uv in b.edges]

    def _order(self, b, moves, own):
        """The order of moves whose first free spots lie nearest to where each part was asked, tried on the lifted board without placing or routing.
        Depth first, nearest spot first, so the first full order is the greedy one and the bound cuts most of the others short.
        ponytail: at most ORDER_STEPS steps, which is every order of 6 parts; with more, the best order found by then."""
        refs, memo, best, steps = {m[0] for m in moves}, {}, [math.inf, moves], itertools.count()

        def spot(m, placed):
            key = (m[0], frozenset(placed))
            if key not in memo:
                ref, dx, dy, angle, radius, *rest = m
                side = rest[0] if len(rest) > 0 else None
                radial = rest[1] if len(rest) > 1 else None
                x, y = b.poses[ref][:2]
                want = (x + dx, y + dy)
                find = functools.partial(_free_spots, b, ref, want, angle, radius, own, self.classes, self.scope, refs - {ref}, side=side, radial=radial)
                if ref not in memo:   # the nearest places free of what stays, searched once; then only those are checked against the parts placed so far
                    memo[ref] = [q for q in find(tries=12) if _spot_turn(q, angle, radial) % 360 or math.dist(q, (x, y)) >= .05]
                spots = (find(placed, 1, memo[ref]) or find(placed, 2)) if placed else memo[ref]
                spots = [q for q in spots if _spot_turn(q, angle, radial) % 360 or math.dist(q, (x, y)) >= .05]
                memo[key] = (spots[0], math.dist(spots[0], want)) if spots else (None, 100)   # no spot costs more than any distance
            return memo[key]

        def search(done, placed, cost):
            if cost >= best[0] or next(steps) >= ORDER_STEPS:
                return
            if len(done) == len(moves):
                best[:] = cost, done
            for (at, d), m in sorted(((spot(m, placed), m) for m in moves if m not in done), key=lambda k: k[0][1]):
                radial = m[6] if len(m) > 6 else None
                search(done + [m], placed + (((m[0], at, _spot_turn(at, m[3], radial)),) if at else ()), cost + d)   # no spot: nothing placed
        search([], (), 0)
        return best[1]

    def _hits(self, s, refs):
        """DRC on the scratch board; refuse new errors that name a moved part."""
        d, hit = self._drc(s), collections.Counter()
        for r in refs:
            hit += errors(d, r) - errors(self.known, r)
        del hit["starved_thermal"]   # its zone copper is not reconnected yet; the final DRC still counts this
        if hit:
            raise Rejected(f"{', '.join(refs)} would hit existing tracks there: {dict(hit)}")
        return d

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
        if not again:
            self._last_incomplete = set()
        first = {n: i for i, n in enumerate(self.spec.route_first)}
        nets = sorted(nets, key=lambda n: first.get(n, len(first)))   # the spec's route_first ahead of the rest, the rest in the order given
        pairs = [n for n in nets if self._partner(n) in nets]
        rest = [n for n in nets if n not in pairs]
        is_rail = lambda n: len(self.board.pads[n]) > RAIL_PADS
        # Left alone, KRT narrows a power trace to the board minimum when space is tight, and DRC accepts it.
        # So ask for a width explicitly. KRT may still neck down at small pads;
        # _accept rejects the result if the net ends up too narrow.
        jobs = [("py_router/route_diff.py", [n, p], self._width(n), False) for n in pairs if n < (p := self._partner(n))]
        width = self._width
        for (w, _), group in sorted(_grouped(rest, lambda n: (width(n), self._neck(n))).items(),
                                    key=lambda kv: (min(first.get(n, len(first)) for n in kv[1]), all(map(is_rail, kv[1])), -(kv[0][0] or 0))):
            if RAILS_LAST:
                non_rails = [n for n in group if not is_rail(n)]
                rails = [n for n in group if is_rail(n)]
                ordered = sorted(non_rails + rails, key=lambda n: first.get(n, len(first)))   # route_first beats rails-last
                mixed = bool(non_rails and rails)
            else:
                ordered, mixed = group, False
            mixed |= bool(set(group) & first.keys())
            jobs.append(("py_router/route.py", ordered, w, mixed))
        incomplete = False
        for script, group, w, mixed in jobs:
            if group:
                report = s.out / "report.json"
                report.unlink(missing_ok=True)
                rule, paired = self.spec.pair(group[0]), script.endswith("route_diff.py")
                extra = ("--ordering", "original") if mixed and "--ordering" not in options else ()
                if away := [r for r in self.spec.apart if set(r.nets) & set(group)]:   # KRT holds both sides apart while either routes
                    ka = lambda n: re.sub(r"[:,;\s]", "?", pattern(n))   # characters its rule syntax reserves
                    extra += ("--keep-away", *(f"{ka(r.a)}:{ka(r.b)}:{r.mm}" for r in away), "--keep-away-free", APART_FREE)
                sizes, rules = [(["--track-width", w] if w else [], ())], [self.spec.rule(n) for n in group]
                if not paired and rules[0] and rules[0].neck_width_mm < w:   # every net of a group has the same widths
                    # KRT necks at a pad only from a --power-nets width down to --track-width: at 0.3 mm alone it never reached U3.2 on camera-block.
                    names, most = [pattern(n) for n in group], min(r.max_neck_mm for r in rules)
                    taper = min(NECK_TAPER_MM, most)
                    sizes.insert(0, (["--power-nets", *names, "--power-nets-widths", *[w] * len(names), "--track-width", rules[0].neck_width_mm,
                                      "--neckdown-length", most - taper, "--neckdown-taper-length", taper],
                                     {p.ref for n in group for p in s.board.pads[n]}))
                before = s.board
                for size, carry in sizes:
                    with _min_width(s.pcb, self._neck(group[0]), carry):
                        self._run(s, script, "--nets", *map(pattern, group), *options, *extra, *size,
                                  *(["--diff-pair-gap", rule.gap_mm, "--diff-pair-intra-match", "--length-match-tolerance", rule.max_skew_mm] if rule else []),
                                  "--json-out", report)
                    if not carry or not any(_worse(r.violations(s.board, n), r.violations(before, n)) for n, r in zip(group, rules)):
                        break
                    s.write(before.text)   # KRT may also neck in mid-track, which the rule refuses: one open pin is better than losing the whole edit
                    report.unlink(missing_ok=True)
                r = json.loads(report.read_text()) if report.exists() else {}
                self._last_incomplete.update(r.get("failed_single") or ())
                self._last_incomplete.update(r.get("open_single") or ())
                self._last_incomplete.update(d["net_name"] for d in (r.get("failed_multipoint") or ()) if isinstance(d, dict) and d.get("net_name"))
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
        if self.classes.hole_gap and script.startswith("py_router/route"):
            args += ("--hole-to-hole-clearance", self.classes.hole_gap)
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
        s.write(_drawings_back(s.board.text, out.read_text()))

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
        lost = a.counts() - b.counts() - collections.Counter(map(_key, stripped))
        lost = {k[0] for k in lost} & a.zone_nets
        if lost:
            raise Rejected(f"the router removed zone-net copper elsewhere on {sorted(lost)}")
        for r in self.spec.apart:   # a hard rule: no edit may bring the two nets closer than they were below the limit
            if set(r.nets) & changed_nets(a, b):
                old, now = r.violations(a), r.violations(b)
                if _worse(now, old):
                    raise Rejected(now[0][1])
        for n in sorted(changed_nets(a, b)):
            if self.spec.rule(n) or self.spec.pair(n):
                own = lambda board: [v for r in (self.spec.rule(n), self.spec.pair(n)) if r for v in r.violations(board, n)]   # apart was checked above
                old, now = own(a), own(b)
                if _worse(now, old):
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


def _drawings_back(before, after):
    """`after` with the board's own texts and graphics on the layers they had in `before`: KRT moves those on copper to the silkscreen, because it doesn't
    see them. The DRC does, so a track across one still counts as an error.
    shortcut: a logo inside a footprint without pads stays moved, handle those blocks too when a board has one."""
    layer = re.compile(r'\(layer "?[^")\s]+"?(?: knockout)?\)')
    drawn = lambda text: [(at, layer.sub("", text[slice(*at)], count=1)) for at in top_blocks(text) if text.startswith("(gr_", at[0])]
    was = {bare: before[slice(*at)] for at, bare in drawn(before)}
    for at, bare in reversed(drawn(after)):
        if bare in was:
            after = after[:at[0]] + was[bare] + after[at[1]:]
    return after


def _turned(pad, centre, angle):
    """A pad's offset from its part's centre after turning the part."""
    dx, dy, a = pad.x - centre[0], pad.y - centre[1], math.radians(angle)
    return dx * math.cos(a) + dy * math.sin(a), -dx * math.sin(a) + dy * math.cos(a)


def _shape(b, ref, want, angle):
    """The part's pads and courtyard box with its centre at `want`, turned by `angle`."""
    x, y = b.poses[ref][:2]

    def move(p):
        dx, dy = _turned(p, (x, y), angle)
        return p._replace(x=want[0] + dx, y=want[1] + dy, angle=p.angle + angle)
    return [move(p) for ps in [*b.pads.values(), b.loose] for p in ps if p.ref == ref], b.yards.get(ref) and move(b.yards[ref])


def _open_pads(d, nets):
    """(net, pad, ref) of every pad on these nets that the DRC lists as open."""
    return sorted({(m[2], m[1], m[3]) for u in d["unconnected_items"] for i in u["items"]
                   if (m := re.search(r"[Pp]ad (\S+) \[(.+?)\] of (\S+)", i["description"])) and m[2] in nets})


def _open_pad(d, net, name, ref):
    """Whether the DRC lists this pad as open. Whole names only: pad 1 of C1 is not pad 1 of C15."""
    said = re.compile(rf"[Pp]ad {re.escape(name)} \[{re.escape(net)}\] of {re.escape(ref)}(?![\w-])")
    return any(said.search(i["description"]) for u in d["unconnected_items"] for i in u["items"])


def _parse_side(side):
    """Validate and normalize an optional cardinal side string."""
    if side is None:
        return None
    s = side.upper()
    if s not in SIDES:
        raise Rejected("side must be N, S, E, or W")
    return s


def _cu_layers(layers):
    return {l for l in layers if l.endswith(".Cu")}


def _cu_overlap(l1, l2):
    c1, c2 = _cu_layers(l1), _cu_layers(l2)
    return "*.Cu" in c1 or "*.Cu" in c2 or bool(c1 & c2)


def _shared_cu(l1, l2):
    c1, c2 = _cu_layers(l1), _cu_layers(l2)
    if "*.Cu" in c1 and "*.Cu" in c2:
        return {"*.Cu"}
    if "*.Cu" in c1:
        return c2
    if "*.Cu" in c2:
        return c1
    return c1 & c2


def _radial_map(b, ref, there, own, signal, out_pads):
    """Best rotation for each cardinal side of `there`: signal pad faces `there`, rail/zone pad faces away."""
    x0, y0 = b.poses[ref][:2]
    dir_to_turn = {}
    for d, (ux, uy) in SIDES.items():
        cx, cy = there.x + 2 * ux, there.y + 2 * uy

        def score_turn(turn):
            offs = {p.name: _turned(p, (x0, y0), turn) for p in own.values()}
            at = {name: (cx + dx, cy + dy) for name, (dx, dy) in offs.items()}
            dist_sig = sum(math.dist(at[p.name], (there.x, there.y)) for p in signal)
            dist_out = sum(math.dist(at[p.name], (there.x, there.y)) for p in out_pads)
            out_vec = (sum(offs[p.name][0] for p in out_pads), sum(offs[p.name][1] for p in out_pads))
            sig_vec = (sum(offs[p.name][0] for p in signal), sum(offs[p.name][1] for p in signal))
            dot = (out_vec[0] - sig_vec[0]) * ux + (out_vec[1] - sig_vec[1]) * uy
            return round(dist_sig, 2), -round(dist_out, 2), -round(dot, 2), turn
        dir_to_turn[d] = min((0, 90, 180, 270), key=score_turn)
    return (there.x, there.y), dir_to_turn


def _spot_turn(at, default_turn, radial):
    if radial is None:
        return default_turn
    target_xy, dir_to_turn = radial
    vx, vy = at[0] - target_xy[0], at[1] - target_xy[1]
    d = ("E" if vx >= 0 else "W") if abs(vx) >= abs(vy) else ("S" if vy >= 0 else "N")
    return dir_to_turn[d]


def _free_spots(b, ref, want, angle, radius, own, classes, scope, ignore=(), placed=(), tries=TRIES, among=None, side=None, radial=None):
    """Up to `tries` places near `want` where the part touches no other part, no track that stays and no board edge, nearest first and 1 mm apart.
    Parts in `ignore` are about to move away and do not count. `placed` holds (ref, centre, turn) of parts put elsewhere in a plan
    that is only being tried out; their refs belong in `ignore` too, so only their new places count. `among`: check only these places."""
    ignore = {*ignore, *(m[0] for m in placed)}
    x, y = b.poses[ref][:2]
    turns = set(radial[1].values()) if radial is not None else {angle}
    shaped = {t: _shape(b, ref, want, t) for t in turns}
    all_pads = [p for pads_t, _ in shaped.values() for p in pads_t]
    shapes = [_shape(b, *m) for m in placed]
    reach = radius + max(math.dist(want, p[3:5]) + math.hypot(p.w, p.h) / 2 for p in all_pads) + 1
    pad_layers = {l for p in all_pads for l in p.layers}
    tracks = [(c, c.size / 2, classes.clearance(c.net)) for c in b.copper if c.net not in own and (c.kind == "via" or c.layer in pad_layers or "*.Cu" in pad_layers)
              and point_to_track(want, c) < reach]
    stay = [q for ps in [*b.pads.values(), b.loose] for q in ps if q.ref != ref and q.ref not in ignore] + [q for s in shapes for q in s[0]]
    for q in (q for q in stay if math.dist(want, q[3:5]) < reach + math.hypot(q.w, q.h) / 2 and (pad_layers & {*q.layers} or "*.Cu" in pad_layers or "*.Cu" in q.layers)):
        a, half = math.radians(q.angle), min(q.w, q.h) / 2   # a pad as a thick track along its long side
        (u, v), long = ((math.cos(a), -math.sin(a)) if q.w >= q.h else (math.sin(a), math.cos(a))), abs(q.w - q.h) / 2
        tracks.append((Copper(None, q.net, "pad", ((q.x - u * long, q.y - v * long), (q.x + u * long, q.y + v * long)), None, None, 0, False), half, classes.clearance(q.net or "")))
    edge = b.edges
    tracks += [(Copper(None, "", "edge", uv, None, None, 0, False), 0, getattr(classes, "edge", .2)) for uv in edge]
    beyond = lambda at: sum((v > at[1]) != (n > at[1]) and at[0] < u + (at[1] - v) * (m - u) / (n - v) for (u, v), (m, n) in edge) % 2   # edges crossed on the way out
    yard_layers = next((y.layers for _, y in shaped.values() if y), None)
    if yard_layers:
        others = [o for o in [*(o for r, o in b.yards.items() if r != ref and r not in ignore), *(s[1] for s in shapes if s[1])] if o.layers == yard_layers and math.dist(want, o[3:5]) < reach + math.hypot(o.w, o.h)]
    steps = [i * .25 for i in range(-round(radius / .25), round(radius / .25) + 1)]
    out = []
    if side:
        sx, sy = SIDES[side]
        key = lambda d: (d[0] * sx + d[1] * sy < 0.25, math.hypot(*d))
    else:
        key = lambda d: math.hypot(*d)
    grid = sorted(((u, v) for u in steps for v in steps if math.hypot(u, v) <= radius), key=key)
    for dx, dy in grid if among is None else [(u - want[0], v - want[1]) for u, v in among]:
        at = (want[0] + dx, want[1] + dy)
        if any(math.dist(at, o) < 1 for o in out):
            continue
        t = _spot_turn(at, angle, radial)
        pads, yard = shaped[t]
        if yard and any(overlap(yard._replace(x=yard.x + dx, y=yard.y + dy), o) for o in others):
            continue
        here = [(p._replace(x=p.x + dx, y=p.y + dy), classes.clearance(p.net or "")) for p in pads]
        if beyond(at) != beyond((x, y)) or not all(scope.holds((p.x, p.y)) for p, _ in here):
            continue
        if scope.keepout and not clear_of(scope.keepout, [p for p, _ in here], yard and yard._replace(x=yard.x + dx, y=yard.y + dy)):
            continue
        if all(c.net == p.net and c.kind not in ("pad", "edge") or pad_to_track(p, c) >= (gap if c.kind == "edge" else half + .8 * max(gap, mine)) for p, mine in here for c, half, gap in tracks):
            out.append(at)
            if len(out) == tries:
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
def _min_width(pcb, width, carry=()):
    """Raise the minimum track width in a scratch project for one routing call, so KRT stops necking at the rule's limit.
    The parts in `carry` are recorded as carrying current: KRT draws a power net's whole branch to a pull-up at --track-width, and our rule has no such exception."""
    pro = Path(pcb).with_suffix(".kicad_pro")
    if not width:
        yield
        return
    old = pro.read_text()
    data = json.loads(old)
    data.setdefault("board", {}).setdefault("design_settings", {}).setdefault("rules", {})["min_track_width"] = width
    if carry:
        data.setdefault("kicad_routing_tools", {})["power_roles"] = {ref: {"role": "pass_through"} for ref in sorted(carry)}
    pro.write_text(json.dumps(data))
    try:
        yield
    finally:
        pro.write_text(old)


def _worse(now, old):
    """Rule violations [(size, text)]: more of them, or as many but larger in all."""
    total = lambda v: (len(v), round(sum(x[0] for x in v), 2))
    return total(now) > total(old)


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
