"""Independent .kicad_pcb reader and copper remover. It deliberately shares no code with the router it checks."""
import collections
import functools
import math
import re
from pathlib import Path

SHAPES = ("fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc", "fp_curve")   # not fp_text, which also sits on the Fab layer
RAIL_PADS = 4   # a net with more pads than this is a shared rail, such as +1V8
TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[()]|[^\s()]+')


def sexpr(text):
    stack = [[]]
    for m in TOKEN.finditer(text):
        t = m.group()
        if t == "(":
            stack.append([])
        elif t == ")":
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(re.sub(r"\\(.)", r"\1", t[1:-1]) if t[0] == '"' else t)
    if len(stack) != 1:
        raise ValueError("unbalanced s-expression")
    return stack[0][0]


def unlock(pcb, nets):
    """Take the lock off every track and via of these nets in the board file: how many there were."""
    b = Board(pcb)
    if unknown := [n for n in nets if n not in b.pads]:
        raise ValueError(f"no such nets on the board: {unknown}")
    text, held = b.text, [c for c in b.copper if c.locked and c.net in nets]
    for (a, z) in sorted((c.span for c in held), reverse=True):
        text = text[:a] + re.sub(r"\s*\(locked yes\)", "", text[a:z]) + text[z:]
    Path(pcb).write_text(text)
    return len(held)


def kids(node, name):
    return [c for c in node if isinstance(c, list) and c and c[0] == name]


def val(node, name, default=None):
    k = kids(node, name)
    return k[0][1:] if k else default


def reference(footprint):
    """KiCad 8+ stores the reference as a property; older files use fp_text."""
    return next((p[2] for p in kids(footprint, "property") if p[1] == "Reference"),
                next((t[2] for t in kids(footprint, "fp_text") if t[1] == "reference"), None))


def _xy(node, name):
    return tuple(round(float(v), 4) for v in val(node, name)[:2])


class Pad(collections.namedtuple("Pad", "ref name net x y w h angle layers")):
    def covers(self, pt, layer=None):
        if layer and not any(l in (layer, "*.Cu") for l in self.layers):
            return False
        dx, dy, a = pt[0] - self.x, pt[1] - self.y, math.radians(self.angle)
        return (abs(dx * math.cos(a) - dy * math.sin(a)) <= self.w / 2 + .01
                and abs(dx * math.sin(a) + dy * math.cos(a)) <= self.h / 2 + .01)


# points: the two ends of a track, or the one centre of a via. span: character range in the file.
Copper = collections.namedtuple("Copper", "span net kind points mid layer size locked")


def key(c):
    """A copper item without its place in the file, so boards can be compared."""
    return c.net, c.kind, tuple(sorted(c.points)), c.mid, c.layer, c.size


class Board:
    def __init__(self, path):
        self.text = Path(path).read_text()
        self.copper, self.poses = [], {}
        self.yards, self.bodies = {}, {}   # ref: its courtyard / its body (the Fab layer) as a box, in the form of a pad
        self.kinds, self.values = {}, {}   # ref: footprint name / the part's value
        self.locked = set()   # refs of locked footprints
        self.zone_nets, self.pads, self.loose = set(), collections.defaultdict(list), []   # loose: pads without a net
        self.pours = []   # (net, layers, outline points) of each pour
        t = re.search(r"\(general\s*\(thickness ([\d.]+)", self.text)
        self.thickness = float(t[1]) if t else 1.6
        names, nodes = {}, []
        for span in top_blocks(self.text):
            head = self.text[span[0] + 1:span[1]].split(None, 1)[0].rstrip(")")
            if head in ("net", "segment", "arc", "via", "zone", "footprint"):
                nodes.append((span, sexpr(self.text[slice(*span)])))
        for _, n in nodes:
            if n[0] == "net":
                names[n[1]] = n[2]

        def net(n):   # KiCad 10 stores net names; older files store net numbers.
            v = val(n, "net")
            return names.get(v[-1], v[-1]) if v else ""

        for span, n in nodes:
            if n[0] in ("segment", "arc"):
                self.copper.append(Copper(span, net(n), n[0], (_xy(n, "start"), _xy(n, "end")),
                                          _xy(n, "mid") if n[0] == "arc" else None, val(n, "layer")[0],
                                          float(val(n, "width")[0]), val(n, "locked") == ["yes"]))
            elif n[0] == "via":
                self.copper.append(Copper(span, net(n), "via", (_xy(n, "at"),), None, None,
                                          float(val(n, "size")[0]), val(n, "locked") == ["yes"]))
            elif n[0] == "zone":
                teardrop = any(kids(a, "teardrop") for a in kids(n, "attr"))
                name = (val(n, "net_name") or [net(n)])[0]
                if name and not teardrop and not kids(n, "keepout"):
                    self.zone_nets.add(name)
                    for poly in kids(n, "polygon"):
                        pts = [tuple(map(float, q)) for x in kids(poly, "pts")[0][1:] for q in ([x[1:3]] if x[0] == "xy" else [val(x, e) for e in ("start", "mid", "end")])]
                        self.pours.append((name, val(n, "layers") or val(n, "layer") or [], pts))
            elif n[0] == "footprint":
                self._footprint(n, net)

    def _footprint(self, f, net):
        ref = reference(f)
        x, y, rot = ([float(v) for v in val(f, "at")] + [0.0])[:3]
        self.poses[ref] = (x, y, rot, val(f, "layer")[0])
        self.kinds[ref] = f[1]
        self.values[ref] = next((p[2] for p in kids(f, "property") if p[1] == "Value"), "")
        if val(f, "locked") == ["yes"]:
            self.locked.add(ref)
        c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
        for found, layer in ((self.yards, ".CrtYd"), (self.bodies, ".Fab")):
            pts = []
            for k in (k for k in f if isinstance(k, list) and k[0] in SHAPES and (val(k, "layer") or [""])[0].endswith(layer)):
                if k[0] == "fp_circle":
                    (cx, cy), end = (tuple(map(float, val(k, v)[:2])) for v in ("center", "end"))
                    r = math.dist((cx, cy), end)
                    pts += [(cx - r, cy - r), (cx + r, cy + r)]
                else:
                    pts += [tuple(map(float, q[1:3])) for q in [*(e for v in ("start", "mid", "end") for e in kids(k, v)), *(e for ps in kids(k, "pts") for e in kids(ps, "xy"))]]
            if pts:
                (x0, y0), (x1, y1) = map(min, zip(*pts)), map(max, zip(*pts))
                px, py = (x0 + x1) / 2, (y0 + y1) / 2
                found[ref] = Pad(ref, "", "", x + px * c + py * s, y - px * s + py * c, x1 - x0, y1 - y0, rot, [val(f, "layer")[0]])
        for p in kids(f, "pad"):
            if val(p, "at") and val(p, "size"):
                px, py, pr = ([float(v) for v in val(p, "at")] + [0.0])[:3]
                (self.pads[net(p)] if net(p) else self.loose).append(Pad(ref, p[1], net(p), round(x + px * c + py * s, 4), round(y - px * s + py * c, 4),
                                             *map(float, val(p, "size")), pr, val(p, "layers")))

    def nets_of(self, ref):
        return {n for n, ps in self.pads.items() if any(p.ref == ref for p in ps)}

    def length(self, net):
        return sum(track_length(c) for c in self.copper if c.net == net and c.kind != "via")

    def vias(self, net):
        return sum(c.net == net and c.kind == "via" for c in self.copper)

    def widths(self, net):
        """(average, main and narrow width), or None for an unrouted net. At least 10% of the length is no wider than `narrow`."""
        by = collections.Counter()
        for c in self.copper:
            if c.net == net and c.kind != "via":
                by[c.size] += track_length(c)
        total = sum(by.values())
        if not total:
            return None
        run = 0
        for narrow in sorted(by):
            run += by[narrow]
            if run >= total / 10:
                break
        return sum(w * l for w, l in by.items()) / total, by.most_common(1)[0][0], narrow

    @functools.cached_property
    def edges(self):
        """The board edge as line pieces, read once per board."""
        return [uv for way in outline(self) for uv in zip(way, way[1:])]

    def counts(self):
        """Copper as a multiset, ignoring file order and track direction."""
        return collections.Counter(map(key, self.copper))

    def without(self, doomed):
        text = self.text
        for start, end in sorted((c.span for c in doomed), reverse=True):
            text = text[:start] + text[end:]
        return text

    def local_zone_copper(self, *refs):
        """Zone-net tracks and vias that serve only these parts' pads. Parts that move together must be asked about together: a track between two of them
        serves neither alone, and once stayed behind as a dead stub that counted as open."""
        gone = {}
        for net in set().union(*map(self.nets_of, refs)) & self.zone_nets:
            mine = [p for p in self.pads[net] if p.ref in refs]
            others = [p for p in self.pads[net] if p.ref not in refs]
            live = [c for c in self.copper if c.net == net and not c.locked]
            front = [c for c in live if any(p.covers(q, c.layer) for p in mine for q in c.points)]
            while front:
                c = front.pop()
                if c.span in gone or any(p.covers(q, c.layer) for p in others for q in c.points):
                    continue
                gone[c.span] = c
                for q in c.points:
                    near = [o for o in live if o.span not in gone and any(math.dist(q, r) < .01 for r in o.points)
                            and (o.layer is None or c.layer is None or o.layer == c.layer)]
                    if sum(o.kind != "via" for o in near) <= 1:   # two or more tracks is a junction: shared copper
                        front += near
        return list(gone.values())


def top_blocks(text):
    depth = 0
    for m in TOKEN.finditer(text):
        if m.group() == "(":
            depth += 1
            if depth == 2:
                start = m.start()
        elif m.group() == ")":
            if depth == 2:
                yield start, m.end()
            depth -= 1


def track_length(c):
    a, b = c.points
    return math.dist(a, c.mid) + math.dist(c.mid, b) if c.mid else math.dist(a, b)


def pair_partner(net, nets):
    """The likely other half of a differential pair, by name: KiCad's P/N and +/- endings, plus the common DP/DM."""
    swap = {"P": "NM", "N": "P", "M": "P", "+": "-", "-": "+"}
    return next((o for c in swap.get(net[-1:], "") if (o := net[:-1] + c) in nets), None)


def point_to_track(pt, c):
    (ax, ay), (bx, by) = c.points[0], c.points[-1]   # a via has one point
    d2 = (bx - ax) ** 2 + (by - ay) ** 2
    t = max(0, min(1, ((pt[0] - ax) * (bx - ax) + (pt[1] - ay) * (by - ay)) / d2)) if d2 else 0
    return math.dist(pt, (ax + t * (bx - ax), ay + t * (by - ay)))


def pad_to_track(pad, c):
    """Distance from a pad, taken as a rectangle, to the centre line of a track. 0 if they cross."""
    a = math.radians(pad.angle)
    turn = lambda q: ((q[0] - pad.x) * math.cos(a) - (q[1] - pad.y) * math.sin(a), (q[0] - pad.x) * math.sin(a) + (q[1] - pad.y) * math.cos(a))
    p, q, w, h = turn(c.points[0]), turn(c.points[-1]), pad.w / 2, pad.h / 2
    lo, hi = 0, 1   # the part of the track inside the rectangle (Liang-Barsky)
    for s, e, m in ((p[0], q[0], w), (p[1], q[1], h)):
        if e == s:
            lo, hi = (lo, hi) if abs(s) <= m else (1, 0)
        else:
            t = sorted(((-m - s) / (e - s), (m - s) / (e - s)))
            lo, hi = max(lo, t[0]), min(hi, t[1])
    if lo <= hi:
        return 0
    flat = c._replace(points=(p, q))
    return min([math.hypot(max(abs(x) - w, 0), max(abs(y) - h, 0)) for x, y in (p, q)] + [point_to_track((x, y), flat) for x in (-w, w) for y in (-h, h)])


def outline(b):
    """The board edge as point lists. ponytail: an arc is drawn through its middle point, and circles and curves are left out."""
    for s in top_blocks(b.text):
        if b.text.startswith("(gr_", s[0]) and "Edge.Cuts" in b.text[slice(*s)]:
            n = sexpr(b.text[slice(*s)])
            at = [tuple(map(float, val(n, v)[:2])) for v in ("start", "mid", "end") if kids(n, v)]
            if n[0] == "gr_rect":
                (a, c), (e, f) = at
                at = [(a, c), (e, c), (e, f), (a, f), (a, c)]
            if n[0] in ("gr_line", "gr_arc", "gr_rect"):
                yield at


def inside(pt, poly):
    """Whether a point lies inside a closed outline, by the edges crossed on the way out."""
    x, y = pt
    return sum((v > y) != (n > y) and x < u + (y - v) * (m - u) / (n - v) for (u, v), (m, n) in zip(poly, poly[1:] + poly[:1])) % 2 == 1


def overlap(p, q):
    """Do two pads, taken as rectangles, overlap?"""
    def axes(r):
        a = math.radians(r.angle)
        return (math.cos(a), -math.sin(a)), (math.sin(a), math.cos(a))
    spread = lambda r, u: sum(m / 2 * abs(u[0] * v[0] + u[1] * v[1]) for m, v in zip((r.w, r.h), axes(r)))
    return all(abs((p.x - q.x) * u[0] + (p.y - q.y) * u[1]) < spread(p, u) + spread(q, u) - .001 for u in axes(p) + axes(q))


def changed_nets(a, b):
    ca, cb = a.counts(), b.counts()
    return {k[0] for k in (ca - cb) + (cb - ca)}


def moved(a, b):
    return {r for r in a.poses | b.poses if a.poses.get(r) != b.poses.get(r)}


def ideal_length(pads):
    """Octilinear distance, or an octilinear minimum spanning tree for three or more pads."""
    def dist(p, q):
        dx, dy = abs(p.x - q.x), abs(p.y - q.y)
        return max(dx, dy) + (math.sqrt(2) - 1) * min(dx, dy)
    todo, total = list(pads[1:]), 0.0
    best = {id(p): dist(pads[0], p) for p in todo}
    while todo:
        p = min(todo, key=lambda q: best[id(q)])
        todo.remove(p)
        total += best[id(p)]
        for q in todo:
            best[id(q)] = min(best[id(q)], dist(p, q))
    return total


def spanning(pads):
    """Pad pairs of the shortest tree that joins them all."""
    joined, todo, out = pads[:1], list(pads[1:]), []
    while todo:
        p, q = min(((p, q) for p in joined for q in todo), key=lambda pq: math.dist(pq[0][3:5], pq[1][3:5]))
        out.append((p, q))
        joined.append(q)
        todo.remove(q)
    return out


def flylines(b, parts):
    """(net, pad, pad, whether a movable part is at either end) for every signal connection. Pours and shared rails have none: they would hide the rest."""
    return [(n, p, q, p.ref in parts or q.ref in parts) for n, ps in b.pads.items() if n not in b.zone_nets and 2 <= len(ps) <= RAIL_PADS for p, q in spanning(ps)]


def segments_cross(a, b, c, d):
    ccw = lambda u, v, w: (v[0] - u[0]) * (w[1] - u[1]) - (v[1] - u[1]) * (w[0] - u[0])
    o1, o2, o3, o4 = ccw(a, b, c), ccw(a, b, d), ccw(c, d, a), ccw(c, d, b)
    return o1 * o2 < 0 and o3 * o4 < 0
