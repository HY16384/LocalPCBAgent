"""Hybrid Layout Spec: the Manager's rules. The edit scope, minimum widths, differential pairs, nets kept apart, routing order and placement hints."""
import collections
import copy
import dataclasses
import fnmatch
import json
import math
import re
from pathlib import Path

from .board import Pad, overlap, pair_partner, point_to_track, track_length
from .clean import owned

# Without a scope, only these parts may move. Shifting a connector, microphone or mounting hole can
# shorten a trace and still ruin the product, and boards rarely lock such parts.
MOVABLE = re.compile(r"(R|C|L|FB)\d+")
# The whole last part of the name must look like a rail, so I2C_1V8_SCL and FB_5V don't match.
POWER_NAME = re.compile(r"(?!.*(^|[/_])(EN|FB|SS|PG|MODE)_)(.*/)?([A-Z]+_)?([+-]?\d+V\d*(_[A-Z]+)?|[+-]?\d+\.\d+V|V(CC|DD|BAT|IN|BUS|SYS|OUT|ANA)\w*|B[+-]|BAT[+-]?|SW|PMID)", re.I)


def within(box, pt):
    return box[0] <= pt[0] <= box[2] and box[1] <= pt[1] <= box[3]


def clear_of(keepout, pads, yard):
    """Whether a part stands outside every keepout box: its courtyard, or its pads if it has none."""
    boxes = [Pad("", "", "", (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0, 0, []) for x0, y0, x1, y1 in keepout]
    return not any(overlap(p, k) for k in boxes for p in ([yard] if yard else pads))


@dataclasses.dataclass
class Scope:
    allowed_refs: list | None = None
    allowed_nets: list | None = None
    allowed_bbox: list | None = None   # where new copper may go, and parts too unless place_bbox is given
    place_bbox: list | None = None     # where parts may go: a rail that feeds a far IC needs more room for its tracks than the parts do
    keepout: list = dataclasses.field(default_factory=list)   # boxes no movable part's courtyard may overlap, such as a bus corridor; tracks may cross them

    def check(self, b):
        bad = [r for r in self.allowed_refs or [] if r not in b.poses] + [n for n in self.allowed_nets or [] if n not in b.pads]
        if bad:
            raise ValueError(f"scope names unknown parts or nets: {bad}")
        outside = [n for n in self.allowed_nets or [] if any(not self.inside((p.x, p.y)) for p in b.pads[n])]
        if outside:
            raise ValueError(f"allowed_nets with pads outside allowed_bbox can never be rerouted: {outside}")
        if self.place_bbox and not (self.inside(self.place_bbox[:2]) and self.inside(self.place_bbox[2:])):
            raise ValueError("place_bbox must lie inside allowed_bbox")
        if bad := [k for k in self.keepout if len(k) != 4 or not (k[0] < k[2] and k[1] < k[3])]:
            raise ValueError(f"keepout boxes must be [x0, y0, x1, y1] with x0 < x1 and y0 < y1: {bad}")

    def inside(self, pt):
        return not self.allowed_bbox or within(self.allowed_bbox, pt)

    def holds(self, pt):
        """Whether a pad may stand here, as far as the box goes; see clear_of for the keepouts."""
        box = self.place_bbox or self.allowed_bbox
        return not box or within(box, pt)

    def can_move(self, ref):
        return ref in self.allowed_refs if self.allowed_refs is not None else bool(MOVABLE.fullmatch(ref or ""))

    def can_route(self, net):
        return self.allowed_nets is None or net in self.allowed_nets


@dataclasses.dataclass
class NetWidth:
    """Tracks must be at least min_width_mm wide, apart from short necks that end at a pad."""
    nets: list
    min_width_mm: float
    neck_width_mm: float
    max_neck_mm: float
    exempt_pads: list = dataclasses.field(default_factory=list)   # "U5.3": a low-current branch, such as a sense pin

    def violations(self, b, net):
        """[(length in mm, description)], one for each stretch of track that breaks the rule."""
        copper = [c for c in b.copper if c.net == net]
        tracks = [c for c in copper if c.kind != "via"]
        thin = [c for c in tracks if c.size < self.min_width_mm - 1e-6]
        wide = [c for c in tracks if c.size >= self.min_width_mm - 1e-6]
        pads = b.pads[net]
        at_pad = lambda q, layer: next((p for p in pads if p.covers(q, layer)), None)
        # A via joins two thin tracks into one neck, unless wide copper also reaches it.
        vias = [c for c in copper if c.kind == "via" and not any(_touch(c, w) for w in wide)]
        anchors = wide + [c for c in copper if c.kind == "via" and c not in vias]
        out, todo = [], thin + vias
        while todo:
            run, front = [], [todo.pop()]
            while front:
                c = front.pop()
                run.append(c)
                # Necks on either side of a pad are separate necks.
                near = [o for o in todo if _touch(c, o, lambda q, layer: not at_pad(q, layer))]
                todo = [o for o in todo if o not in near]
                front += near
            run = [c for c in run if c.kind != "via"]
            if not run:
                continue
            length, narrowest = sum(map(track_length, run)), min(c.size for c in run)
            ends = {f"{p.ref}.{p.name}" for c in run for q in c.points if (p := at_pad(q, c.layer))}
            joints = []   # separate places where this run meets wide copper
            for q, reach in ((q, w.size) for w in anchors for c in run for q, _ in _meet(c, w)):
                if all(math.dist(q, p) > reach for p in joints):
                    joints.append(q)
            if ends and ends <= set(self.exempt_pads) and len(joints) <= 1:
                continue   # a dead-end branch to exempt pads only, so it carries nothing for the rest of the net
            why = ([f"is {length:.1f} mm long (limit {self.max_neck_mm} mm)"] if length > self.max_neck_mm + 1e-6 else []) \
                + ([f"narrows to {narrowest:.2f} mm (limit {self.neck_width_mm} mm)"] if narrowest < self.neck_width_mm - 1e-6 else []) \
                + (["does not end at a pad"] if not ends else [])
            if why:
                x, y = run[0].points[0]
                out.append((length, f"width: {net} track below {self.min_width_mm} mm near ({x:.1f}, {y:.1f}) {' and '.join(why)}"
                                    + (f", at {', '.join(sorted(ends))}" if ends else "")))
        return out


@dataclasses.dataclass
class DiffPair:
    """Both sides keep the given width and gap, except for max_uncoupled_mm in total, and match in length."""
    net_p: str
    net_n: str
    width_mm: float
    gap_mm: float
    max_skew_mm: float
    max_uncoupled_mm: float
    tolerance_mm: float = .03   # allowed error in both width and gap; corners measure slightly wide

    @property
    def nets(self):
        return [self.net_p, self.net_n]

    def uncoupled(self, b, net):
        """(length of track on one side that misses the width or the gap, the (width, gap) used most)"""
        other = self.net_n if net == self.net_p else self.net_p
        theirs = [c for c in b.copper if c.net == other and c.kind != "via"]
        off, used = 0, collections.Counter()
        for c in (c for c in b.copper if c.net == net and c.kind != "via"):
            near = [o for o in theirs if o.layer == c.layer]
            (ax, ay), (bx, by) = c.points
            steps = max(1, round(track_length(c) / .05))
            for i in range(steps):   # ponytail: arcs are sampled along their chord; follow the curve if a board uses wide arcs
                t = (i + .5) / steps
                pt = ax + t * (bx - ax), ay + t * (by - ay)
                gap = min((point_to_track(pt, o) - (c.size + o.size) / 2 for o in near), default=math.inf)
                used[round(c.size, 2), round(gap, 2)] += track_length(c) / steps
                if max(abs(gap - self.gap_mm), abs(c.size - self.width_mm)) > self.tolerance_mm + 1e-6:
                    off += track_length(c) / steps
        return off, used.most_common(1)[0][0] if used else None

    def skew(self, b):
        # ponytail: every via counts as the full board thickness, which overstates vias that stop at an inner layer
        p, n = (b.length(x) + b.thickness * b.vias(x) for x in self.nets)
        return abs(p - n)

    def violations(self, b, net=None):
        if not any(c.net in self.nets for c in b.copper):
            return []   # unrouted: the unconnected tier already counts it
        (off, used), skew = max((self.uncoupled(b, x) for x in self.nets), key=lambda u: u[0]), self.skew(b)
        name, out = f"pair: {self.net_p} / {self.net_n}", []
        if off > self.max_uncoupled_mm + 1e-6:
            out.append((off, f"{name} misses {self.width_mm} mm width or {self.gap_mm} mm gap for {off:.1f} mm (limit {self.max_uncoupled_mm} mm); "
                             f"it is mostly {used[0]} mm wide with a {used[1]} mm gap"))
        if skew > self.max_skew_mm + 1e-6:
            out.append((skew, f"{name} differs in length by {skew:.2f} mm, vias included (limit {self.max_skew_mm} mm)"))
        return out


APART_FREE = 1.5   # mm around a net's own pads where Apart doesn't look, as KRT's --keep-away-free: a pin must be able to leave its package


@dataclasses.dataclass
class Apart:
    """Tracks and vias of two nets stay at least mm apart, edge to edge on the same layer, such as a buck's FB and SW.
    Pads don't count, and neither does copper within APART_FREE of its own net's pads: an IC's pins sit closer than any such rule."""
    a: str
    b: str
    mm: float

    @property
    def nets(self):
        return [self.a, self.b]

    def gap(self, b):
        """(closest edge-to-edge distance in mm, where), or (inf, None) while either net has no copper outside its pads' free radius."""
        best = (math.inf, None)
        for net, other in ((self.a, self.b), (self.b, self.a)):
            pads, theirs = b.pads.get(net, []), [c for c in b.copper if c.net == other]
            for c in (c for c in b.copper if c.net == net):
                for pt in _samples(c):
                    if any(math.dist(pt, (p.x, p.y)) < APART_FREE for p in pads):
                        continue
                    for o in theirs:
                        if c.layer and o.layer and c.layer != o.layer:
                            continue   # a via has no layer: it is on all of them
                        d = point_to_track(pt, o) - (c.size + o.size) / 2
                        if d < best[0]:
                            best = (d, pt)
        return best

    def violations(self, b, net=None):
        d, at = self.gap(b)
        if d >= self.mm - 1e-6:
            return []
        return [(round(self.mm - d, 3), f"apart: {self.a} and {self.b} come {max(d, 0):.2f} mm close near ({at[0]:.1f}, {at[1]:.1f}) (limit {self.mm} mm)")]


def _samples(c, step=.1):
    """Points every `step` mm along a track's centre line (arcs along their chord, as elsewhere here); a via's centre."""
    if c.kind == "via":
        return [c.points[0]]
    (ax, ay), (bx, by) = c.points
    n = max(1, round(track_length(c) / step))
    return [(ax + i / n * (bx - ax), ay + i / n * (by - ay)) for i in range(n + 1)]


def _meet(a, b):
    """Points where two pieces of copper join, with the layer."""
    if a.layer and b.layer and a.layer != b.layer:
        return
    for c, o in ((a, b), (b, a)):
        for q in c.points:
            # Straight-line test: close enough for an arc's ends, approximate along its curve.
            gap = point_to_track(q, o) if o.kind != "via" else math.dist(q, o.points[0])
            if gap <= max(o.size, .02) / 2:
                yield q, c.layer or o.layer


def _touch(a, b, where=lambda q, layer: True):
    return any(where(*m) for m in _meet(a, b))


def hole_gap(dru):
    """The largest distance between two holes that a .kicad_dru asks for, in mm; 0 if it says nothing. KRT follows the file's other rules, but takes this
    one from the project settings. It gets one value for all, so a rule for some nets only holds for every via: stricter than needed, never a new error."""
    text, mm = re.sub(r"^\s*#.*", "", dru, flags=re.M), {"mm": 1, "um": .001, "mil": .0254, "in": 25.4}
    rules = re.findall(r"\(constraint\s+hole_to_hole\b(?:\s*\((?:opt|max)[^)]*\))*\s*\(min\s+([^)]*)\)", text)
    try:
        return max((float(m[1]) * mm[m[2]] for r in rules for m in [re.fullmatch(r'"?([\d.]+)\s*(mm|um|mil|in)"?\s*', r)]), default=0)
    except TypeError as e:
        raise ValueError(f"cannot read the hole_to_hole rules of the .kicad_dru: {rules}") from e


class Classes:
    """Default track widths from the project's net classes. KiCad treats these as defaults, not minimums."""

    def __init__(self, pcb):
        pro = Path(pcb).with_suffix(".kicad_pro")
        data = json.loads(pro.read_text()) if pro.exists() else {}
        s = data.get("net_settings") or {}
        self.width_of = {c["name"]: c.get("track_width") for c in s.get("classes") or []}
        self.clearance_of = {c["name"]: c.get("clearance") for c in s.get("classes") or []}
        self.via_of = {c["name"]: (c["via_diameter"], c["via_drill"]) for c in s.get("classes") or [] if c.get("via_diameter")}
        self.priority = {c["name"]: c.get("priority", 0) for c in s.get("classes") or []}
        self.patterns = [(p["pattern"], p["netclass"]) for p in s.get("netclass_patterns") or []]
        self.assigned = s.get("netclass_assignments") or {}
        self.default = self.width_of.get("Default")
        rules = ((data.get("board") or {}).get("design_settings") or {}).get("rules", {})
        self.board_min, self.edge = rules.get("min_track_width", 0), rules.get("min_copper_edge_clearance", .2)
        dru = Path(pcb).with_suffix(".kicad_dru")
        gap = hole_gap(dru.read_text()) if dru.exists() else 0
        self.hole_gap = gap if gap > rules.get("min_hole_to_hole", 0) else None   # mm between two holes, where the board's own rules ask for more than its settings

    def width(self, net):
        return self._value(net, self.width_of)

    def clearance(self, net):
        return self._value(net, self.clearance_of) or 0

    def via(self, net):
        """(diameter, drill) of the net class's via."""
        return self._value(net, self.via_of) or (.6, .3)

    def _value(self, net, table):
        # ponytail: wildcard patterns only. KiCad also accepts regular expressions; add them if a project uses one.
        a = self.assigned.get(net) or []
        names = ([a] if isinstance(a, str) else list(a)) + [c for p, c in self.patterns if fnmatch.fnmatchcase(net, p)]
        return next((w for n in sorted(names, key=lambda n: self.priority.get(n, 0)) if (w := table.get(n))), table.get("Default"))


@dataclasses.dataclass
class Spec:
    scope: Scope = dataclasses.field(default_factory=Scope)
    net_width: list = dataclasses.field(default_factory=list)
    no_width_rule: list = dataclasses.field(default_factory=list)   # nets the Manager confirms need no width rule
    diff_pair: list = dataclasses.field(default_factory=list)
    no_pair_rule: list = dataclasses.field(default_factory=list)    # nets whose names look like pairs but aren't
    apart: list = dataclasses.field(default_factory=list)
    route_first: list = dataclasses.field(default_factory=list)     # nets the router takes before all others, in this order
    macro_hints: list = dataclasses.field(default_factory=list)     # [{"ref", "near": pad, "side"}]: where Mover puts a part first; soft
    decouple: dict = dataclasses.field(default_factory=dict)        # {"C210": "U4.5" or "U4"}: the pin or IC a part serves; clean.py measures its stray distance to it
    cleanliness: bool = False                                       # add the penalty in clean.py to the routing cost. Off for older tasks, so their scores stay comparable
    goal: str = ""                                                  # shown to the model, never scored
    declared: bool = False                                          # False when the run has no spec file

    @classmethod
    def load(cls, path):
        return cls.parse(json.loads(Path(path).read_text()))

    @classmethod
    def parse(cls, d):
        d = copy.deepcopy(d)
        if d.pop("version", None) != 1:
            raise ValueError("the spec needs \"version\": 1")
        hard = d.pop("hard_constraints", {})
        spec = cls(Scope(**d.pop("scope", {})), [NetWidth(**r) for r in hard.pop("net_width", [])], hard.pop("no_width_rule", []),
                   [DiffPair(**r) for r in hard.pop("diff_pair", [])], hard.pop("no_pair_rule", []), [Apart(**r) for r in hard.pop("apart", [])],
                   d.pop("route_first", []), d.pop("macro_hints", []), d.pop("decouple", {}), d.pop("cleanliness", False), d.pop("goal", ""), True)
        for k in ("design_intent", "macro_floorplan"):   # not used yet
            d.pop(k, None)
        if d or hard:
            raise ValueError(f"the spec has sections that are not enforced yet: {sorted([*d, *hard])}")
        return spec

    def check(self, b, classes):
        """Stop before any edit if the spec doesn't fit the board or forgets a power net."""
        self.scope.check(b)
        seen, pads = set(), {f"{p.ref}.{p.name}": p.net for ps in b.pads.values() for p in ps}
        for r in self.net_width:
            for n in r.nets:
                if n not in b.pads or n in seen:
                    raise ValueError(f"net_width names {n!r}, which {'has two rules' if n in seen else 'is not on the board'}")
                seen.add(n)
            if not 0 < r.neck_width_mm <= r.min_width_mm or r.max_neck_mm < 0:
                raise ValueError(f"net_width for {r.nets}: need 0 < neck_width_mm <= min_width_mm and max_neck_mm >= 0")
            if r.neck_width_mm < classes.board_min:
                raise ValueError(f"net_width for {r.nets}: neck_width_mm is below the project's minimum track width of {classes.board_min} mm")
            if bad := [p for p in r.exempt_pads if pads.get(p) not in r.nets]:
                raise ValueError(f"exempt_pads not on {r.nets}: {bad}")
        if bad := [n for n in self.no_width_rule if n not in b.pads or n in seen]:
            raise ValueError(f"no_width_rule names unknown nets or nets that have a rule: {bad}")
        if self.no_width_rule and not classes.board_min:
            raise ValueError("no_width_rule leaves those nets to the project's minimum track width, which is not set")
        for r in self.diff_pair:
            for n in r.nets:
                if n not in b.pads or n in seen or n in b.zone_nets:
                    raise ValueError(f"diff_pair names {n!r}, which is not on the board, has two rules or has a copper pour")
                seen.add(n)
            if not (r.width_mm > 0 and r.gap_mm > 0 and min(r.max_skew_mm, r.max_uncoupled_mm, r.tolerance_mm) >= 0):
                raise ValueError(f"diff_pair {r.nets}: width and gap must be positive, and the limits can't be negative")
            if r.gap_mm < (c := max(classes.clearance(n) for n in r.nets)):
                raise ValueError(f"diff_pair {r.nets}: gap_mm is below the project's {c} mm clearance, so KRT would widen it")
        for r in self.apart:
            if r.a == r.b or not {r.a, r.b} <= b.pads.keys() or not r.mm > 0:
                raise ValueError(f"apart {r.nets}: needs two different nets on the board and mm > 0")
        if bad := [n for n in self.route_first if n not in b.pads]:
            raise ValueError(f"route_first names nets that are not on the board: {bad}")
        pads = {f"{p.ref}.{p.name}" for ps in b.pads.values() for p in ps}
        by_ref = collections.defaultdict(list)
        for p in (p for ps in [*b.pads.values(), b.loose] for p in ps):
            by_ref[p.ref].append(p)
        if bad := {r: o for r, o in self.decouple.items() if not self.scope.can_move(r) or len(by_ref.get(r, ())) != 2 or not owned(b, by_ref[r], by_ref, o)}:
            raise ValueError(f"decouple {bad}: needs a movable two-pad part, and an IC or a pin (U4 or U4.5) that shares a net with it other than ground")
        for h in self.macro_hints:
            if (set(h) - {"ref", "near", "side"} or h.get("ref") not in b.poses or not self.scope.can_move(h["ref"]) or h.get("near") not in pads
                    or h["near"].rsplit(".", 1)[0] == h["ref"] or h.get("side") not in (None, "N", "S", "E", "W")):
                raise ValueError(f"macro_hint {h}: needs a movable part on the board, a pad of another part and side N, S, E or W (or none)")
        if bad := [n for n in self.no_pair_rule if n not in b.pads or self.pair(n)]:
            raise ValueError(f"no_pair_rule names unknown nets or nets that have a rule: {bad}")
        if self.declared and (missing := self.undecided_pairs(b)):
            raise ValueError(f"likely differential pairs without a decision; add a diff_pair rule or list them in no_pair_rule: {missing}")
        if self.declared and (missing := self.undecided(b, classes)):
            raise ValueError(f"likely power nets without a width decision; add a net_width rule or list them in no_width_rule: {missing}")

    def undecided(self, b, classes):
        """Likely power nets with neither a rule nor the Manager's word that none is needed."""
        done, base = {n for r in self.net_width + self.diff_pair for n in r.nets} | set(self.no_width_rule), classes.default or .2
        wide = max(.4, 2 * base)

        def power(n):
            if n in b.zone_nets and re.search(r"GND|VSS", n, re.I):
                return False                                        # a ground pour carries the current
            w = b.widths(n)
            return bool(n in b.zone_nets or POWER_NAME.fullmatch(n) or (classes.width(n) or 0) >= wide or (w and w[1] >= wide))
        return sorted(n for n, ps in b.pads.items() if len(ps) > 1 and n not in done and self.scope.can_route(n) and power(n))

    def undecided_pairs(self, b):
        return sorted((n, p) for n in b.pads if (p := self.partner(b, n)) and n < p and not self.pair(n)
                      and (self.scope.can_route(n) or self.scope.can_route(p)))

    def pair(self, net):
        return next((r for r in self.diff_pair if net in r.nets), None)

    def partner(self, b, net):
        """The other half of a pair: the Manager's rule first, then a guess from the name."""
        if r := self.pair(net):
            return r.net_n if net == r.net_p else r.net_p
        if net in self.no_pair_rule or not (p := pair_partner(net, b.pads)):
            return None
        return None if p in self.no_pair_rule or self.pair(p) or {net, p} & b.zone_nets else p

    def rule(self, net):
        return next((r for r in self.net_width if net in r.nets), None)

    def violations(self, b, net=None):
        """[(length in mm, description)] for one net, or for every net with a rule."""
        return [v for r in self.net_width for n in r.nets if net in (None, n) for v in r.violations(b, n)] \
            + [v for r in self.diff_pair if net is None or net in r.nets for v in r.violations(b)] \
            + [v for r in self.apart if net is None or net in r.nets for v in r.violations(b)]
