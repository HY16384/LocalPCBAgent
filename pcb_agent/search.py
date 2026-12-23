"""B3: search placements in memory against clean.placement_cost, about a millisecond a step, and route only the best.

A layout is {ref: (dx, dy, turn)} against the lifted board: the board without the block's own tracks. A spot is legal if the edit tools'
own free-spot check says so, so place_layout can put the parts exactly there. Regroupings ("kicks") are larger moves from one vocabulary:
  {"op": "turn_cluster", "ref": IC, "angle": 90|180|270}   an IC with the small parts it serves, turned about the IC
  {"op": "shift_cluster", "ref": IC, "dx": mm, "dy": mm}
  {"op": "swap", "ref": A, "other": B}                     two small parts trade places, each keeping its direction (an L/C chain the other way)
  {"op": "turn", "ref": PART, "angle": 90|180|270}
"""
import collections
import copy
import functools
import itertools
import math
import random
import time

from . import clean
from .policies import Scripted, pour_fixes
from .spec import clear_of, within
from .board import RAIL_PADS, Copper, flylines, ideal_length, overlap, pad_to_track, point_to_track, spanning
from .tools import _free_spots, _shape

GRID, SETTLE_MM, INSET_MM = .25, (3, 8), 1   # a part is put on this grid; a kick that lands a part on another one moves it to the nearest free spot this close
SWEEP_STEPS = 3000   # anneal steps after each IC turn in Search.sweep
STEPS, T0, T1, KICK_T = 30000, 20, .2, .1   # anneal steps per round, start and end temperature (mm of cost), and the start temperature after a kick (times T0)
RESTART = 3   # rounds of kicks without a better board before the next round sweeps afresh
POLISH_S = 210   # seconds kept at the end for Scripted to polish the best board; rounds run until then (B3's 4 fixed rounds left 48-75% to polish)
FIX_OPEN, FIX_EDITS = (1, 4), 3   # a layout that adds no errors and leaves this many open gets at most FIX_EDITS reroutes of open signal nets first
OPPOSITE_MM, OPPOSITE_COST = .8, 5   # mm of search cost for each pad within OPPOSITE_MM of a same-net pad on the other side (a pour pad over another pad is fine: the designer does it)
# overlapping one there: B3's tof U2 on top of J1 left J1.5 and U2.5 0.2 mm apart, open. A cost and not a ban: the designer's U2 sits on J1 too.
SPOKES, SPOKE_COST, SPOKE_GAP, SPOKE_REACH = 3, 4, .2, .25   # a pour pad wants SPOKES of its four spoke ways free of other pads; each one short costs
# SPOKE_COST mm. B3's camera: of GND pads with 2 ways free 42% ended starved_thermal after routing, with 3 12%, with 4 none. Tracks do the rest.
CHANNEL_MM = .3   # room left between a part's pads and other copper beyond the full clearance, so the router can get out: check 1 refused 9 of 10 layouts without it
KEEP = 4096   # places remembered by each of Search's caches: an anneal keeps coming back to the same few
snap = lambda v: round(v / GRID) * GRID


class Inset:
    """The scope with its box shrunk by INSET_MM, so the router has room inside it; never past where the parts start."""
    def __init__(self, scope, b, refs):
        pads = [(p.x, p.y) for ps in [*b.pads.values(), b.loose] for p in ps if p.ref in refs]
        x0, y0, x1, y1 = scope.place_bbox or scope.allowed_bbox or (-1e9, -1e9, 1e9, 1e9)
        self.box = [min(x0 + INSET_MM, *(p[0] for p in pads)), min(y0 + INSET_MM, *(p[1] for p in pads)),
                    max(x1 - INSET_MM, *(p[0] for p in pads)), max(y1 - INSET_MM, *(p[1] for p in pads))]

        self.keepout = scope.keepout

    def holds(self, pt):
        return within(self.box, pt)


class Roomy:
    """Net classes as the free-spot check sees them, with a routing channel added: it allows 80% of the clearance, so this undoes that too."""
    def __init__(self, classes, mm=CHANNEL_MM):
        self.c, self.mm, self.edge = classes, mm, getattr(classes, "edge", .2)

    def clearance(self, net):
        return (self.c.clearance(net) + self.mm) / .8


def moved(b, changes):
    """The board with parts moved by {ref: (dx, dy, turn)}. In memory only, and without their tracks."""
    out = copy.copy(b)

    def shift(p):
        if p.ref not in changes:
            return p
        dx, dy, turn = changes[p.ref]
        x, y = b.poses[p.ref][:2]
        c, s, u, v = math.cos(math.radians(turn)), math.sin(math.radians(turn)), p.x - x, p.y - y
        return p._replace(x=x + u * c + v * s + dx, y=y - u * s + v * c + dy, angle=p.angle + turn)
    out.pads = collections.defaultdict(list, {n: [shift(p) for p in ps] for n, ps in b.pads.items()})
    out.loose = [shift(p) for p in b.loose]
    out.yards, out.bodies = ({r: shift(p) for r, p in boxes.items()} for boxes in (b.yards, b.bodies))
    out.poses = {r: (x + changes[r][0], y + changes[r][1], a + changes[r][2], l) if r in changes else (x, y, a, l) for r, (x, y, a, l) in b.poses.items()}
    return out


def _side(p):
    """F.Cu or B.Cu for a pad on one side only; None for a through-hole pad."""
    cu = [l for l in p.layers if l.endswith(".Cu")]
    return cu[0] if cu in (["F.Cu"], ["B.Cu"]) else None


def _as_track(p):
    """A pad as a thick track along its long side, the way the free-spot check sees it: (track, half its width)."""
    a, half = math.radians(p.angle), min(p.w, p.h) / 2
    (u, v), long = ((math.cos(a), -math.sin(a)) if p.w >= p.h else (math.sin(a), math.cos(a))), abs(p.w - p.h) / 2
    return Copper(None, p.net, "pad", ((p.x - u * long, p.y - v * long), (p.x + u * long, p.y + v * long)), None, None, 0, False), half


def _turn(u, v, turn):   # the way moved() turns a pad about its part
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    return u * c + v * s, -u * s + v * c


class Cells:
    """Things by the CELL_MM square of the board they reach into: `at` finds, without a look at the rest, all within `reach` of a point and a few more."""
    CELL_MM = 2

    def __init__(self, boxed, reach):
        self.cells = collections.defaultdict(list)
        for (x0, y0, x1, y1), thing in boxed:
            for i in range(math.floor((x0 - reach) / self.CELL_MM), math.floor((x1 + reach) / self.CELL_MM) + 1):
                for j in range(math.floor((y0 - reach) / self.CELL_MM), math.floor((y1 + reach) / self.CELL_MM) + 1):
                    self.cells[i, j].append(thing)

    def at(self, x, y):
        return self.cells.get((math.floor(x / self.CELL_MM), math.floor(y / self.CELL_MM)), ())


def _box(pts, half=0):
    xs, ys = zip(*pts)
    return min(xs) - half, min(ys) - half, max(xs) + half, max(ys) + half


def _crossings(ours, others):
    """How many of these lines cross: board.segments_cross written out, because it runs a thousand times a step."""
    n = 0
    for ax, ay, bx, by in ours:
        u, v = bx - ax, by - ay
        for cx, cy, dx, dy in others:
            if (u * (cy - ay) - v * (cx - ax)) * (u * (dy - ay) - v * (dx - ax)) < 0:
                s, t = dx - cx, dy - cy
                n += (s * (ay - cy) - t * (ax - cx)) * (s * (by - cy) - t * (bx - cx)) < 0
    return n


# One layout and the parts of its cost: {ref: place}, {ref: Search._put}, {net: Search._net}, crossings between nets with pads in the block, and per part
# out_of_line, stray mm and spokes short. The next cost() starts from it and works out again only what the moved parts touch.
Known = collections.namedtuple("Known", "at put nets crossed line stray short")


class Search:
    def __init__(self, t, refs, weights=clean.WEIGHTS):
        self.t, self.refs, self.w, self.own, self.classes = t, list(refs), weights, t.scope.allowed_nets, Roomy(t.classes)
        self.tight = Roomy(t.classes, 0)   # the full clearance and no channel: at the edit tools' 80% a layout passes here and then fails KiCad's DRC
        gone = {c.span: c for c in t.board.copper if c.net in self.own and not c.locked}
        gone.update({c.span: c for c in t.board.local_zone_copper(*refs)})
        with t._scratch() as s:
            s.write(t.board.without(list(gone.values())))
            self.b = s.board
        b, count = self.b, collections.Counter(p.ref for ps in [*self.b.pads.values(), self.b.loose] for p in ps)
        self.small = [r for r in self.refs if count[r] == 2]
        self.ics = [r for r in self.refs if count[r] > 2]
        big = max(b.pads, key=lambda n: len(b.pads[n]))   # ground: everything shares it
        self.cluster = {ic: [] for ic in self.ics}
        self.owners = t.spec.decouple
        for r in self.small:   # a small part goes with the IC the spec says it serves, or else the one it shares most nets with, then the nearest one
            if r in self.owners:
                if (ic := next((i for i in self.ics if self.owners[r] == i or self.owners[r].rpartition(".")[0] == i), None)):
                    self.cluster[ic].append(r)
                continue
            shared = lambda ic: (len((b.nets_of(r) & b.nets_of(ic)) - {big}), -math.dist(b.poses[r][:2], b.poses[ic][:2]))
            if self.ics and shared(ic := max(self.ics, key=shared))[0]:
                self.cluster[ic].append(r)
        self.scope = Inset(t.scope, b, self.refs)
        self.box = self.scope.box
        self.under = {side: [(p, *_as_track(p)) for ps in [*b.pads.values(), b.loose] for p in ps if p.ref not in self.refs and _side(p) not in (None, side)]
                      for side in ("F.Cu", "B.Cu")}   # ponytail: block parts on opposite sides are not checked against each other; all start on one side
        self.pour, self._below, self._ways = b.zone_nets, {}, {}
        poured = {(n, l) for n, layers, _ in b.pours for l in layers}
        self.fed = {r for ps in [*b.pads.values(), b.loose] for p in ps if p.ref in self.refs and (p.net, _side(p)) in poured for r in [p.ref]}
        self.poured = poured
        # What a part in the box can touch. Every step looks at all of it, so nothing farther away is kept.
        x0, y0, x1, y1 = self.box
        far = 1 + max(map(self.classes.clearance, {*b.pads, *(c.net for c in b.copper)}))
        def close(pts, half):
            xs, ys = zip(*pts)
            return min(xs) - half < x1 + far and max(xs) + half > x0 - far and min(ys) - half < y1 + far and max(ys) + half > y0 - far
        keep = lambda ps: [p for p in ps if p.ref in self.refs or close([p[3:5]], math.hypot(p.w, p.h) / 2)]
        self.near = copy.copy(b)
        self.near.pads = collections.defaultdict(list, {n: ps for n, all_ in b.pads.items() if (ps := keep(all_))})
        self.near.loose, self.near.copper = keep(b.loose), [c for c in b.copper if close([*c.points, *([c.mid] if c.mid else [])], c.size / 2)]
        self.fixed = Cells([(_box([p[3:5]]), (p, *_as_track(p))) for ps in [*self.near.pads.values(), self.near.loose] for p in ps
                            if p.ref not in self.refs and (_side(p) or "*.Cu" in p.layers)], 3)
        self.alone = {r: self._only(r) for r in self.refs}   # each part as a board of its own: moving it need not look through the rest
        self._prepare_legal()
        self._prepare_cost(count)

    def _only(self, r):
        out = copy.copy(self.b)
        out.pads = {n: mine for n, ps in self.b.pads.items() if (mine := [p for p in ps if p.ref == r])}
        out.loose, out.poses = [p for p in self.b.loose if p.ref == r], {r: self.b.poses[r]}
        out.yards, out.bodies = {r: self.b.yards[r]} if r in self.b.yards else {}, {}
        return out

    def _prepare_legal(self):
        """What _free_spots works out anew for every spot, and that stays the same while only the block's parts move."""
        b = self.near
        self._stand, self._free, self._around, self._faces = (functools.lru_cache(KEEP)(f) for f in (self._stand, self._free, self._around, self._faces))
        self.gap = {roomy: functools.lru_cache(None)(c.clearance) for roomy, c in ((True, self.classes), (False, self.tight))}
        self.layers = {r: frozenset(l for p in self._stand(r, None)[1] for l in p[0].layers) for r in self.refs}
        self.most = .8 * max(map(self.gap[True], {"", *b.pads, *(c.net for c in b.copper)})) + 1e-6   # the widest gap the check asks for
        self.obstacles = [(c, c.size / 2, None if c.kind == "via" else {c.layer}, None) for c in b.copper if c.net not in self.own]
        self.obstacles += [(*_as_track(p), {*p.layers}, p) for ps in [*b.pads.values(), b.loose] for p in ps if p.ref not in self.refs]
        self.obstacles += [(Copper(None, "", "edge", uv, None, None, 0, False), 0, None, None) for uv in b.edges]
        self.edge = getattr(self.classes, "edge", .2)
        # how far each part reaches from its centre, with its courtyard: the same at every angle
        self.size = {r: max([math.dist(at, p[3:5]) + math.hypot(p.w, p.h) / 2 for p in [*(q[0] for q in pads), *([yard] if yard else [])]], default=0)
                     for r in self.refs for at, pads, yard, _ in [self._stand(r, None)]}
        self.yards = Cells([(_box([o[3:5]], math.hypot(o.w, o.h) / 2), o) for r, o in b.yards.items() if r not in self.refs],
                           max((math.hypot(o.w, o.h) / 2 for r, o in b.yards.items() if r in self.refs), default=0))
        self.home = {r: self._outside(b.poses[r][:2]) for r in self.refs}

    def _prepare_cost(self, count):
        """The nets, lines and supply pins the cost looks at. None of them depend on where the parts stand."""
        b, refs, self._last = self.b, {r for r in self.refs if r in self.b.poses}, ()
        self._put, self._net, self._beside = (functools.lru_cache(KEEP)(f) for f in (self._put, self._net, self._beside))
        seen, place, pads = collections.Counter(), {}, collections.defaultdict(list)   # place: a block pad's part and its number in _put
        for p in (p for ps in [*b.pads.values(), b.loose] for p in ps):
            pads[p.ref].append(p)
            if p.ref in refs:
                place[id(p)] = p.ref, seen[p.ref]
                seen[p.ref] += 1
        self.nets = {n: ([place.get(id(p), p) for p in ps], [r for r in self.refs if any(p.ref == r for p in ps)]) for n, ps in sorted(b.pads.items())
                     if n not in b.zone_nets and len(ps) > 1 and any(p.ref in refs for p in ps)}
        self.lined = [n for n, (ps, _) in self.nets.items() if len(ps) <= RAIL_PADS]
        self.rest = [(*p[3:5], *q[3:5]) for n, p, q, _ in flylines(b, ()) if n not in self.nets]
        self.rows = [r for r in b.yards if r in refs and count[r] == 2]   # in the order clean.terms adds them up
        self.beside = Cells([(_box([y[3:5]], y.w + y.h), y) for r, y in b.yards.items() if r not in refs and count[r] == 2],
                            clean.NEAR + .01 + max((b.yards[r].w + b.yards[r].h for r in self.rows), default=0))
        self.serves = {r: [(place[id(p)][1], place.get(id(q), q)) for p, q in clean.served(b, pads[r], pads, (self.owners or {}).get(r))] for r in refs if count[r] == 2}

    def centre(self, lay, r):
        x, y = self.b.poses[r][:2]
        dx, dy, turn = lay.get(r, (0, 0, 0))
        return (x + dx, y + dy), turn

    def legal(self, lay, refs, roomy=True):
        """Each part in refs is free of the board, its copper, and every other part where the layout puts it; with a routing channel unless roomy is False."""
        return all(self._free(r, lay.get(r, (0, 0, 0)), roomy) and all(self._apart(r, lay.get(r, (0, 0, 0)), o, lay.get(o), roomy) for o in self.refs if o != r) for r in refs)

    # legal() asks what _free_spots(radius=0) answers, with the same tests: first against what stays, remembered per place, then against the other parts.
    # The boxes and circles only skip what is too far away to matter.

    def _stand(self, r, place):
        """The part where a layout puts it, or as it is on the board: its centre, [(pad, its radius, itself as a track, half the track's width)], its courtyard,
        and how far from the centre _free_spots looks for things in the way."""
        b, (x, y) = self.alone[r], self.b.poses[r][:2]
        if place is None:
            at, pads, yard = (x, y), [p for ps in [*b.pads.values(), b.loose] for p in ps], b.yards.get(r)
        else:
            at = x + place[0], y + place[1]
            pads, yard = _shape(b, r, at, place[2])
        return at, [(p, math.hypot(p.w, p.h) / 2, *_as_track(p)) for p in pads], yard, max((math.dist(at, p[3:5]) + math.hypot(p.w, p.h) / 2 for p in pads), default=0) + 1

    def _outside(self, at):
        return sum((v > at[1]) != (n > at[1]) and at[0] < u + (at[1] - v) * (m - u) / (n - v) for (u, v), (m, n) in self.near.edges) % 2

    def _around(self, layers, reach):
        """The obstacles that share a layer with a part that has pads on `layers`."""
        return Cells([(box, (*box, c, half, p)) for c, half, on, p in self.obstacles if on is None or on & layers or "*.Cu" in layers or p and "*.Cu" in on
                      for box in [_box(c.points, half)]], reach)

    def _free(self, r, place, roomy):
        """Whether the part may stand here as far as the scope, the board edge and everything that stays goes."""
        at, pads, yard, reach = self._stand(r, place)
        if not all(self.scope.holds((p.x, p.y)) for p, *_ in pads) or self._outside(at) != self.home[r]:
            return False
        if self.scope.keepout and not clear_of(self.scope.keepout, [p for p, *_ in pads], yard):
            return False
        if yard and any(o.layers == yard.layers and math.dist(at, o[3:5]) < reach + math.hypot(o.w, o.h) and overlap(yard, o) for o in self.yards.at(yard.x, yard.y)):
            return False
        gap, near = self.gap[roomy], self._around(self.layers[r], math.ceil(max((k[1] for k in pads), default=0) + max(self.most, self.edge)))
        for p, radius, *_ in pads:
            mine, far = gap(p.net or ""), radius + max(self.most, self.edge)
            for x0, y0, x1, y1, c, half, q in near.at(p.x, p.y):
                if p.x + far < x0 or p.x - far > x1 or p.y + far < y0 or p.y - far > y1 or c.net == p.net and c.kind not in ("pad", "edge"):
                    continue
                if pad_to_track(p, c) < (self.edge if c.kind == "edge" else half + .8 * max(gap(c.net or ""), mine)) and (
                        c.kind == "edge" or (math.dist(at, q[3:5]) < reach + math.hypot(q.w, q.h) / 2 if q else point_to_track(at, c) < reach)):
                    return False
        return True

    def _faces(self, r, o):
        """For each pad of o, whether it shares a layer with a pad of r."""
        return [bool(self.layers[r] & {*p.layers} or "*.Cu" in self.layers[r] or "*.Cu" in p.layers) for p, *_ in self._stand(o, None)[1]]

    def _apart(self, r, place, o, other, roomy):
        """Whether part r here is clear of the block's part o there."""
        at, pads, yard, reach = self._stand(r, place)
        to, theirs, box, _ = self._stand(o, other)
        if math.dist(at, to) > self.size[r] + self.size[o] + self.most:
            return True
        if yard and box and box.layers == yard.layers and math.dist(at, box[3:5]) < reach + math.hypot(box.w, box.h) and overlap(yard, box):
            return False
        gap = self.gap[roomy]
        for (q, wide, c, half), faces in zip(theirs, self._faces(r, o)):
            if faces and math.dist(at, q[3:5]) < reach + wide:
                for p, radius, *_ in pads:
                    if math.dist(p[3:5], q[3:5]) < radius + wide + self.most and pad_to_track(p, c) < half + .8 * max(gap(q.net or ""), gap(p.net or "")):
                        return False
        return True

    def below(self, lay, r):
        """Pads of r too near pads on the other side of the board (see OPPOSITE_MM), remembered per place."""
        key = (r, lay.get(r))
        if key not in self._below:
            n = 0
            for p in _shape(self.alone[r], r, *self.centre(lay, r))[0]:
                for q, c, half in self.under.get(_side(p), ()):
                    if math.dist((p.x, p.y), (q.x, q.y)) < (math.hypot(p.w, p.h) + math.hypot(q.w, q.h)) / 2 + OPPOSITE_MM:
                        gap = pad_to_track(p, c) - half
                        n += p.net and p.net == q.net and gap < OPPOSITE_MM
            self._below[key] = n
        return self._below[key]

    def _spot(self, lay, r, radius, roomy):
        want, turn = self.centre(lay, r)
        placed = tuple((o, *self.centre(lay, o)) for o in lay if o != r)
        return _free_spots(self.near, r, want, turn, radius, self.own, self.classes if roomy else self.tight, self.scope, placed=placed, tries=1)

    def cost(self, lay):
        """clean.placement_cost of the moved board, plus pads below others and starved pour pads: to the last bit what working it all out anew gives,
        because the parts are added up in the same order. Only what the moved parts touch is worked out: a refused step goes back, so two layouts are kept."""
        old = min(self._last, key=lambda k: sum(lay.get(r) != k.at[r] for r in self.refs), default=None)
        new = self._know(lay, old)
        self._last = (new, old) if old else (new,)
        terms = {"crossings": new.crossed + sum(k[2] for k in new.nets.values()), "out_of_line": round(sum(new.line[r] for r in self.rows), 3),
                 "stray_mm": round(sum(new.stray[r] for r in self.serves), 3)}
        return (sum(k[0] for k in new.nets.values()) + sum(self.w[k] * v for k, v in terms.items())
                + OPPOSITE_COST * sum(self.below(lay, r) for r in self.refs) + SPOKE_COST * sum(new.short.values()))

    def _put(self, r, place):
        """The part as moved() puts it: its pads, its courtyard, its pads on copper as starved() takes them, and the box round their centres."""
        m = self.alone[r] if place is None else moved(self.alone[r], {r: place})
        pads = [p for ps in [*m.pads.values(), m.loose] for p in ps]
        ways = [(p, *_as_track(p)) for p in pads if _side(p) or "*.Cu" in p.layers]
        return pads, m.yards.get(r), ways, _box([p[3:5] for p, *_ in ways]) if ways else None

    def _net(self, n, places):
        """A net with its block pads in these places: its ideal length, its (lines at a block pad, other lines), and how many of those cross the lines of nets without one."""
        pads, at = self.nets[n][0], dict(zip(self.nets[n][1], places))
        pads = [self._put(p[0], at[p[0]])[0][p[1]] if type(p) is tuple else p for p in pads]
        ours, others = [], []
        for p, q in spanning(pads) if len(pads) <= RAIL_PADS else ():
            (ours if p.ref in at or q.ref in at else others).append((*p[3:5], *q[3:5]))
        return ideal_length(pads), (ours, others), _crossings(ours, self.rest)

    def _beside(self, r, place):
        """Small parts outside the block that clean._out_of_line may compare this one with."""
        a = self._put(r, place)[1]
        return [o for o in self.beside.at(a.x, a.y) if math.dist(a[3:5], o[3:5]) <= clean.NEAR + a.w + a.h + o.w + o.h]

    def _know(self, lay, old):
        at = {r: lay.get(r) for r in self.refs}
        gone = [r for r in self.refs if not old or at[r] != old.at[r]]
        if not gone:
            return old
        put = {**(old.put if old else {}), **{r: self._put(r, at[r]) for r in gone}}
        touched = [k.put[r] for k in (old,) if k for r in gone] + [put[r] for r in gone]   # where the moved parts were and are
        nets, crossed = dict(old.nets) if old else dict.fromkeys(self.nets), old.crossed if old else 0
        for n, (_, refs) in self.nets.items():
            if any(r in gone for r in refs):
                was, nets[n] = nets[n], self._net(n, tuple(at[r] for r in refs))
                for m in self.lined if n in self.lined else ():
                    if m != n and nets[m]:
                        crossed += self._between(nets[n], nets[m]) - (self._between(was, nets[m]) if was else 0)
        line, stray, short = ({**d} for d in (old[4:] if old else ({}, {}, {})))
        for r in self.rows:
            a = put[r][1]
            if r in gone or any(y and math.dist(a[3:5], y[3:5]) <= clean.NEAR + a.w + a.h + y.w + y.h for _, y, *_ in touched):
                line[r] = clean._out_of_line(a, [*self._beside(r, at[r]), *(put[o][1] for o in self.rows if o != r)])
        for r, pairs in self.serves.items():
            if r in gone or any(type(q) is tuple and q[0] in gone for _, q in pairs):
                stray[r] = min((math.dist(put[r][0][i][3:5], (put[q[0]][0][q[1]] if type(q) is tuple else q)[3:5]) for i, q in pairs), default=0)
        close = lambda p, q: p and q and p[0] < q[2] + 3 and q[0] < p[2] + 3 and p[1] < q[3] + 3 and q[1] < p[3] + 3   # as far as _clear looks
        for r in self.fed:
            if r in gone or any(close(put[r][3], k[3]) for k in touched):
                short[r] = self._short(put[r][2], [k for o in self.refs if o != r and close(put[r][3], put[o][3]) for k in put[o][2]])
        return Known(at, put, nets, crossed, line, stray, short)

    @staticmethod
    def _between(a, b):
        """Crossings of two nets' lines, but for those between two lines without a block pad."""
        (ours, others), (theirs, rest) = a[1], b[1]
        return _crossings(ours, theirs) + _crossings(ours, rest) + _crossings(others, theirs)

    def starved(self, m):
        """Spoke ways short of SPOKES, summed over the block's pads on their own net's pour (see SPOKES)."""
        mine = [(p, *_as_track(p)) for ps in [*m.pads.values(), m.loose] for p in ps if p.ref in self.refs and (_side(p) or "*.Cu" in p.layers)]
        return sum(self._short([k for k in mine if k[0].ref == r], [k for k in mine if k[0].ref != r]) for r in self.fed)

    def _short(self, own, others):
        """The same for one part, by its own pads and those of the block's other parts."""
        short = 0
        for p, *_ in own:
            if p.ref not in self.fed or (p.net, _side(p)) not in self.poured:
                continue
            key = p.ref, p.name, p.x, p.y, p.angle
            if key not in self._ways:   # a step moves one or two parts, so the ways past the pads that never move, and past the part's own, are kept
                a, tips = math.radians(p.angle), []
                for u, v in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    ex = (p.w / 2 if u else p.h / 2) + SPOKE_REACH
                    tips.append(p._replace(x=p.x + (u * math.cos(a) + v * math.sin(a)) * ex, y=p.y + (-u * math.sin(a) + v * math.cos(a)) * ex, w=.3, h=.3, angle=0))
                self._ways[key] = self._clear(p, tips, [*self.fixed.at(p.x, p.y), *own])
            short += max(0, SPOKES - len(self._clear(p, self._ways[key], others)))
        return short

    @staticmethod
    def _clear(p, tips, pads):
        """The spoke ways of pad p that none of these pads blocks."""
        near = [(c, half) for q, c, half in pads if q.net != p.net and abs(q.x - p.x) < 3 and abs(q.y - p.y) < 3 and _side(q) in (None, _side(p))]
        return [t for t in tips if not any(pad_to_track(t, c) - half < SPOKE_GAP for c, half in near)]

    def terms(self, lay):
        return {**clean.terms(moved(self.b, lay), self.refs, self.owners), "opposite": sum(self.below(lay, r) for r in self.refs), "spokes_short": self.starved(moved(self.b, lay))}

    def _set(self, lay, r, at, turn):
        x, y = self.b.poses[r][:2]
        lay[r] = (snap(at[0]) - x, snap(at[1]) - y, turn % 360)

    def apply(self, lay, op):
        """The layout after one kick, or a ValueError saying why it cannot be done. Parts it lands on others are settled nearby."""
        before, lay, kind, r = lay, dict(lay), op.get("op"), op.get("ref")
        if r not in self.refs:
            raise ValueError(f"{r!r} is not a part of the block: {self.refs}")
        if kind in ("turn_cluster", "shift_cluster"):
            if r not in self.cluster:
                raise ValueError(f"{r} is not an IC; ICs: {self.ics}")
            angle = op.get("angle", 0) if kind == "turn_cluster" else 0
            dx, dy = (op.get("dx", 0), op.get("dy", 0)) if kind == "shift_cluster" else (0, 0)
            if kind == "turn_cluster" and angle % 90 or not all(isinstance(v, (int, float)) and abs(v) <= 10 for v in (dx, dy)):
                raise ValueError("angle must be 90, 180 or 270; dx and dy at most 10 mm")
            group = self._cluster(lay, r, angle, dx, dy)
        elif kind == "swap":
            o = op.get("other")
            if r not in self.small or o not in self.small or o == r:
                raise ValueError(f"swap two different small parts: {self.small}")
            (a, ta), (c, tc) = self.centre(lay, r), self.centre(lay, o)
            self._set(lay, r, c, ta)
            self._set(lay, o, a, tc)
            group = [r, o]
        elif kind == "turn":
            if op.get("angle", 0) % 90 or not op.get("angle", 0) % 360:
                raise ValueError("angle must be 90, 180 or 270")
            at, turn = self.centre(lay, r)
            self._set(lay, r, at, turn + op["angle"])
            group = [r]
        else:
            raise ValueError(f"unknown op {kind!r}: turn_cluster, shift_cluster, swap or turn")
        return self.settle(lay, group, before if kind in ("turn_cluster", "shift_cluster") else None)

    def _cluster(self, lay, r, angle, dx, dy):
        """Turn IC r's cluster about the IC by angle and shift it, in place; the parts moved."""
        (cx, cy), _ = self.centre(lay, r)
        group = [r, *self.cluster[r]]
        for m in group:
            (x, y), turn = self.centre(lay, m)
            u, v = _turn(x - cx, y - cy, angle)
            self._set(lay, m, (cx + u + dx, cy + v + dy), turn + angle)
        return group

    def settle(self, lay, refs, before=None):
        """A kicked part may stand closer than the channel, as parts of the start do, but must keep the full clearance. A part that does
        not moves to the nearest spot with a channel, or failing that without one. A cluster's small part that finds none stays where it was
        before the kick (given `before`), say when the turn puts it off the board; the anneal afterwards moves it."""
        for r in refs:
            if not self.legal(lay, [r], roomy=False):
                spot = next((q for mm in SETTLE_MM for roomy in (True, False) if (q := self._spot(lay, r, mm, roomy))), None)
                if not spot and before is not None and r != refs[0]:
                    lay[r] = before[r] if r in before else (0, 0, 0)
                    if self.legal(lay, [r], roomy=False):
                        continue
                if not spot:
                    raise ValueError(f"no free spot for {r} within {SETTLE_MM[-1]} mm of where the kick puts it")
                self._set(lay, r, spot[0], self.centre(lay, r)[1])
        return lay

    def evict(self, lay):
        """The layout with every part that stands in a keepout moved to the nearest free spot outside. The anneal only checks parts it moves,
        so one left inside would stay there, and place_layout would refuse every layout."""
        lay = dict(lay)
        for r in self.refs:
            at, turn = self.centre(lay, r)
            if not clear_of(self.scope.keepout, *_shape(self.b, r, at, turn)):
                x0, y0, x1, y1 = self.box
                spot = next((q for mm in (*SETTLE_MM, math.dist((x0, y0), (x1, y1))) for roomy in (True, False) if (q := self._spot(lay, r, mm, roomy))), None)
                if not spot:
                    raise ValueError(f"no free spot for {r} outside the keepout boxes")
                self._set(lay, r, spot[0], turn)
        return lay

    def _step(self, lay, rng):
        """One small random change: (new layout, parts it moved)."""
        lay, r, k = dict(lay), rng.choice(self.refs), rng.random()
        at, turn = self.centre(lay, r)
        if k < .6:
            self._set(lay, r, (at[0] + rng.gauss(0, 1), at[1] + rng.gauss(0, 1)), turn)
        elif k < .75:
            x0, y0, x1, y1 = self.box
            self._set(lay, r, (rng.uniform(x0, x1), rng.uniform(y0, y1)), turn)
        elif k < .9:
            self._set(lay, r, at, turn + rng.choice((90, 180, 270)))
        elif len(self.small) > 1:
            a, c = rng.sample(self.small, 2)
            (pa, ta), (pc, tc) = self.centre(lay, a), self.centre(lay, c)
            self._set(lay, a, pc, ta)
            self._set(lay, c, pa, tc)
            return lay, [a, c]
        return lay, [r]

    def anneal(self, lay, rng, steps=STEPS, t0=T0, deadline=math.inf):
        """Simulated annealing from a legal layout: (best layout, its cost, steps taken)."""
        cost = self.cost(lay)
        best = (cost, lay)
        for i in range(steps):
            if time.monotonic() > deadline:
                break
            new, refs = self._step(lay, rng)
            if not self.legal(new, refs):
                continue
            c = self.cost(new)
            if c <= cost or rng.random() < math.exp((cost - c) / (t0 * (T1 / T0) ** (i / steps))):
                lay, cost = new, c
                if c < best[0]:
                    best = (c, new)
        return best[1], best[0], i + 1 if steps else 0

    def sweep(self, lay, rng, steps=SWEEP_STEPS, deadline=math.inf):
        """Each IC in turn at its other three angles, with its cluster, a short cool anneal after each; the cheapest layout kept.
        All in memory: 1 + 3 x ICs short anneals, a few seconds; only the winner goes on to be routed. An IC turn inside every anneal step
        instead made camera's layouts 10% dearer than without it."""
        best, cost, _ = self.anneal(lay, rng, steps, deadline=deadline)
        for r in self.ics:
            base = best   # the three angles are each from the same layout, so all four ways get tried
            for angle in (90, 180, 270):
                try:
                    turned = self.apply(base, dict(op="turn_cluster", ref=r, angle=angle))
                except ValueError:
                    continue
                turned, c, _ = self.anneal(turned, rng, steps, T0 * KICK_T, deadline)
                if c < cost:
                    best, cost = turned, c
        return best

    def moves(self, lay):
        """place_layout's arguments: every part where the layout puts it."""
        out = []
        for r in self.refs:
            (x, y), turn = self.centre(lay, r)
            out.append(dict(ref=r, x=round(x, 4), y=round(y, 4), angle=(self.b.poses[r][2] + turn) % 360))
        return out


def same(a, b):
    """Two place_layout move lists put every part within half a millimetre, at the same angle."""
    at = {m["ref"]: m for m in b}
    return all(math.dist((m["x"], m["y"]), (at[m["ref"]]["x"], at[m["ref"]]["y"])) < .5 and (m["angle"] - at[m["ref"]]["angle"]) % 360 < .5 for m in a)


class RandomKick:
    """The control for the model: 1-3 kicks from the same vocabulary, at random."""
    name = "random"

    def __init__(self, seed=0):
        self.rng = random.Random(seed)

    def propose(self, s, obs, lay):
        r = self.rng
        for _ in range(20):
            ops = []
            for _ in range(r.randint(1, 3)):
                kind = r.choice(["turn_cluster", "shift_cluster", "swap", "turn"] if s.ics else ["swap", "turn"])
                if kind == "turn_cluster":
                    ops.append(dict(op=kind, ref=r.choice(s.ics), angle=r.choice((90, 180, 270))))
                elif kind == "shift_cluster":
                    ops.append(dict(op=kind, ref=r.choice(s.ics), dx=r.choice((-3, -2, -1, 1, 2, 3)), dy=r.choice((-3, -2, -1, 1, 2, 3))))
                elif kind == "swap" and len(s.small) > 1:
                    ops.append(dict(op=kind, **dict(zip(("ref", "other"), r.sample(s.small, 2)))))
                else:
                    ops.append(dict(op="turn", ref=r.choice(s.refs), angle=r.choice((90, 180, 270))))
            try:
                for op in ops:
                    lay = s.apply(lay, op)
                return ops, lay
            except ValueError:
                continue
        return [], lay


class Layout:
    """Arms 2-4. Rounds until POLISH_S before the end, each routed if new: Search.sweep and a cool anneal until a layout beats the start, then a kick
    on the best routed board and a cool anneal, with another sweep after RESTART rounds without a better board. The kicks are random unless given.
    Every layout is one transaction, tried on the best board. A layout that adds no errors and leaves 1-FIX_OPEN[1] open gets up to FIX_EDITS
    reroutes of its open signal nets before it is judged. Then Scripted polishes the best board until it runs out of ideas or time."""
    limits = dict(max_non_improving=10 ** 6, stall_limit=10 ** 6, transactions=10 ** 6)   # this policy goes back to the best board itself

    def __init__(self, seed=0, kick=None, seconds=900, steps=STEPS, nudge=()):
        self.nudge = list(nudge)   # parts to put beside their owner first, one edit each: on a good board that beats laying everything out again
        self.seed, self.kick, self.seconds, self.steps = seed, kick or RandomKick(seed), seconds, steps
        self.name = f"layout-{kick.name}" if kick else "layout-search"
        self.first = self.seen = None   # the best score at the start and at the last round
        self.stall = 0   # kick rounds since the best board changed or the last sweep
        self.tools, self.start, self.round, self.routed, self.polish, self.began = None, None, 0, [], None, None
        self.judge, self.fixes, self.tried = False, 0, set()
        self.stats = getattr(kick, "stats", collections.Counter())
        self.trace = []   # per round: what was tried, the search's cost and terms, seconds spent; the run script logs it

    @property
    def note(self):
        return getattr(getattr(self.kick, "m", None), "note", None)

    def describe(self):
        return dict(kick=self.kick.name, restart=RESTART, polish_s=POLISH_S, fix=(FIX_OPEN, FIX_EDITS), steps=self.steps, t0=T0, t1=T1, kick_t=KICK_T, weights=clean.WEIGHTS)

    def _next(self, obs):
        """The next new layout to route, or None when it is time to polish."""
        while time.monotonic() < self.began + self.seconds - POLISH_S:
            k, began, rng = self.round, time.monotonic(), random.Random(f"{self.seed} {self.round}")
            self.round += 1
            if obs["best"] != self.seen:
                self.first, self.seen, self.stall = self.first or obs["best"], obs["best"], 0
            fresh = obs["best"] == self.first or self.stall >= RESTART
            self.stall = 0 if fresh else self.stall + 1
            # always the best board as the harness has it now: a layout searched on the start board can land on a via routed since, and is refused
            s, ops, end = Search(self.tools, self.start.refs, self.start.w), [], self.began + self.seconds - POLISH_S
            if fresh:   # C1: the sweep makes layouts 6-13% cheaper than one hot anneal
                lay = s.sweep(s.evict({}), rng, deadline=end)
            else:
                ops, lay = self.kick.propose(s, obs, s.evict({}))
            lay, cost, steps = s.anneal(lay, rng, self.steps, T0 * KICK_T, end)
            moves = s.moves(lay)
            new = not any(same(moves, m) for m in self.routed)
            self.trace.append(dict(round=k, fresh=fresh, kick=ops, cost=round(cost, 2), terms=s.terms(lay), steps=steps, new=new, s=round(time.monotonic() - began, 1)))
            if new:
                self.routed.append(moves)
                return moves
        return None

    def _fix(self, obs):
        """The next reroute of a block net that may close a split pour, or of an open signal net of the block; or None."""
        own = set(self.tools.scope.allowed_nets) - self.start.pour
        for key, call in pour_fixes(obs):
            if key not in self.tried:
                self.tried.add(key)
                return call
        for how in ("plain", "with blockers"):
            for r in obs["suspects"]:
                if r["open"] and r["net"] in own and (r["net"], how) not in self.tried and (how == "plain" or r["blocking_nets"]):
                    self.tried.add((r["net"], how))
                    return ("reroute_net", {"net": r["net"]}) if how == "plain" else ("reroute_nets", {"nets": [r["net"], *r["blocking_nets"][:2]]})
        return None

    def act(self, obs):
        if self.began is None:
            self.began = time.monotonic()
            self.start = Search(self.tools, self.tools.scope.allowed_refs)
        if obs["results"]:
            self.judge = self.judge and all(r["ok"] for r in obs["results"])   # a refused layout left the best board as it was
            return "submit", {}
        if self.judge:   # the layout just routed: worth a few quick reroutes?
            sc, self.judge, self.tried = obs["score"], False, set()
            self.fixes = FIX_EDITS if sc[0] == 0 and FIX_OPEN[0] <= sc[1] <= FIX_OPEN[1] else 0
        if obs["score"][0] or not obs["score"][1]:
            self.fixes = 0   # a fix broke DRC, or nothing is left open
        while self.fixes > 0:
            self.fixes -= 1
            if call := self._fix(obs):
                self.stats["fix"] += 1
                return call
            self.fixes = 0
        if obs["score"] != obs["best"]:
            return "revert", {"reason": "back to the best board"}
        if self.nudge:
            r, b, pads = self.nudge.pop(0), self.tools.board, collections.defaultdict(list)
            for p in (p for ps in b.pads.values() for p in ps):
                pads[p.ref].append(p)
            _, pin = min(clean.owned(b, pads[r], pads, self.tools.spec.decouple[r]), key=lambda v: math.dist(v[0][3:5], v[1][3:5]))
            return "place_near", {"ref": r, "pad": f"{pin.ref}.{pin.name}"}
        if not self.polish:
            if moves := self._next(obs):
                self.judge = True
                return "place_layout", {"moves": moves}
            self.polish = Scripted()
        return self.polish.act(obs)
