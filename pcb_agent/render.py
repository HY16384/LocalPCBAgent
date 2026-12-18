"""Draw the working area for a small vision model. Prints the legend.

    python -m pcb_agent.render BOARD.kicad_pcb OUT.png '{"parts": [REF], "fence": [x0, y0, x1, y1]}'                    placement view
    python -m pcb_agent.render BOARD.kicad_pcb OUT.png '{"target": NET, "blockers": [NET], "parts": [REF], "layers": ["F.Cu"]}'    copper view

placement: where parts sit, what is free, and the straight connections between pads. No tracks.
copper: tracks, vias and pours by layer, around one net.
"parts" are the movable parts. "bbox" sets the crop, "size" the picture, "active_layer" the side whose parts are drawn as obstacles
(default: the side with most movable parts; draw one picture for each of sides()), "open" the nets that are not fully connected,
"marks" letters to draw: [letter, x, y], or [letter, x0, y0, x1, y1] for a box; "o" is a ring. Both views look from the front.
"""
import collections
import json
import math
import sys

from PIL import Image, ImageDraw, ImageFont

from .board import Board, Copper, Pad, outline, pad_to_track, sexpr, top_blocks
from .tools import RAIL_PADS

SIZE, MARGIN_MM = {"placement": 896, "copper": 640}, {"placement": 1.0, "copper": 2.5}
FREE, GRID, OUTSIDE, WHITE, MOVE = (16, 18, 24), (38, 42, 52), (84, 84, 88), (255, 255, 255), (255, 230, 0)
SIDE = {"F.Cu": (205, 80, 70), "B.Cu": (70, 125, 230)}   # front and back, as in KiCad
INNER = [(70, 200, 90), (190, 110, 255), (255, 160, 40), (40, 200, 200)]
PADS = {"F.Cu": (238, 190, 160), "B.Cu": (165, 200, 240)}
PAD, PIN1, FLY, DIM, POUR, FENCE = (214, 196, 150), (255, 70, 220), (0, 235, 255), (150, 152, 160), (0, 200, 90), (190, 130, 255)
OPEN = (255, 60, 60)
TAGS = [("A", "cyan", (0, 235, 255)), ("B", "magenta", (255, 70, 220)), ("C", "lime", (190, 255, 0))]   # blocking nets


def mix(rgb, share, base=FREE):
    return tuple(round(c * share + b * (1 - share)) for c, b in zip(rgb, base))


def spanning(pads):
    """Pad pairs of the shortest tree that joins them all."""
    joined, todo, out = pads[:1], list(pads[1:]), []
    while todo:
        p, q = min(((p, q) for p in joined for q in todo), key=lambda pq: math.dist(pq[0][3:5], pq[1][3:5]))
        out.append((p, q))
        joined.append(q)
        todo.remove(q)
    return out


def corners(p, grow=0):
    c, s = math.cos(math.radians(p.angle)), math.sin(math.radians(p.angle))
    return [(p.x + x * c + y * s, p.y - x * s + y * c) for x, y in
            ((-p.w / 2 - grow, -p.h / 2 - grow), (p.w / 2 + grow, -p.h / 2 - grow), (p.w / 2 + grow, p.h / 2 + grow), (-p.w / 2 - grow, p.h / 2 + grow))]


def around(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def flylines(b, parts):
    """(net, pad, pad, whether a movable part is at either end) for every signal connection. Pours and shared rails have none: they would hide the rest."""
    return [(n, p, q, p.ref in parts or q.ref in parts) for n, ps in b.pads.items() if n not in b.zone_nets and 2 <= len(ps) <= RAIL_PADS for p, q in spanning(ps)]


def part_shapes(b):
    """{ref: (courtyard, body, pads)}. A part without a courtyard or a drawn body gets the box around its pads."""
    pads, out = collections.defaultdict(list), {}
    for p in (p for ps in [*b.pads.values(), b.loose] for p in ps):
        if any(l.endswith(".Cu") for l in p.layers):   # the rest are solder paste openings
            pads[p.ref].append(p)
    for ref, pose in b.poses.items():
        hull = None
        if pads[ref]:
            x0, y0, x1, y1 = around([q for p in pads[ref] for q in corners(p, .1)])
            hull = Pad(ref, "", "", (x0 + x1) / 2, (y0 + y1) / 2, x1 - x0, y1 - y0, 0, [pose[3]])
        yard = b.yards.get(ref) or b.bodies.get(ref) or hull
        if yard:
            out[ref] = yard, b.bodies.get(ref) or hull or yard, pads[ref]
    return out


def sides(b, parts):
    """The sides that hold movable parts, the one with most first."""
    n = collections.Counter(b.poses[r][3] for r in parts)
    return sorted(n, key=lambda l: (-n[l], l != "F.Cu")) or ["F.Cu"]


def both(p):
    return "*.Cu" in p.layers or "F&B.Cu" in p.layers


def is_hole(pads):
    """A mounting hole takes up both sides. A connector with drilled pins does not: its pins do, but parts may sit under its body."""
    return len(pads) == 1 and both(pads[0])


def pad_side(p):
    return next((rgb for l, rgb in PADS.items() if l in p.layers), PAD)


def is_pin1(b, ref, p, count):
    polar = count >= 3 or ref.startswith(("D", "LED")) or ":CP_" in ":" + b.kinds[ref].split(":")[-1]
    return polar and p.name in ("1", "A1", "K")


class Canvas:
    def __init__(self, b, size, crop):
        x0, y0, x1, y1 = crop
        self.b, self.size, self.edge = b, size, max(24, round(size * .045))
        self.side = max(x1 - x0, y1 - y0)
        self.x0, self.y0 = (x0 + x1 - self.side) / 2, (y0 + y1 - self.side) / 2
        self.k = (size - self.edge) / self.side
        self.img = Image.new("RGB", (size, size), FREE)
        self.d = ImageDraw.Draw(self.img)
        self.taken = []   # boxes that a label may not cover
        self.grey = False   # is any of the picture outside the board?
        self.step = next(s for s in (1, 2, 5, 10, 20, 50, 100) if self.side / s <= 10)
        self.ticks = [[v * self.step for v in range(math.ceil(a / self.step), math.floor((a + self.side) / self.step) + 1)] for a in (self.x0, self.y0)]
        self._off_board()
        for v in self.ticks[0]:
            self.line((v, self.y0), (v, self.y0 + self.side), GRID, 1)
        for v in self.ticks[1]:
            self.line((self.x0, v), (self.x0 + self.side, v), GRID, 1)

    def px(self, q):
        return self.edge + (q[0] - self.x0) * self.k, self.edge + (q[1] - self.y0) * self.k

    def sees(self, pts):
        x0, y0, x1, y1 = around(pts)
        return x0 < self.x0 + self.side and x1 > self.x0 and y0 < self.y0 + self.side and y1 > self.y0

    def crossed(self, a, z):
        """Does this line show in the picture?"""
        half = self.side / 2
        return pad_to_track(Pad("", "", "", self.x0 + half, self.y0 + half, self.side, self.side, 0, []), Copper(None, "", "", (a, z), None, None, 0, False)) == 0

    def line(self, a, z, rgb, w):
        self.d.line([self.px(a), self.px(z)], fill=rgb, width=w)

    def track(self, a, z, rgb, w):
        self.line(a, z, rgb, w)
        for x, y in (self.px(a), self.px(z)):
            self.d.ellipse([x - w / 2, y - w / 2, x + w / 2, y + w / 2], fill=rgb)

    def dashed(self, a, z, rgb, w, dash=9):
        n = max(1, round(math.dist(a, z) * self.k / dash))
        at = lambda i: (a[0] + (z[0] - a[0]) * i / n, a[1] + (z[1] - a[1]) * i / n)
        for i in range(0, n, 2):
            self.line(at(i), at(min(i + 1, n)), rgb, w)

    def poly(self, pts, fill=None, outline=None, width=1):
        self.d.polygon([self.px(q) for q in pts], fill=fill, outline=outline, width=width)

    def _off_board(self):
        """Grey outside the board edge, so only real board looks free. Row by row: between every second edge crossing lies board."""
        for row in range(self.edge, self.size):
            y = self.y0 + (row + .5 - self.edge) / self.k
            xs = sorted(u + (y - v) * (m - u) / (n - v) for (u, v), (m, n) in self.b.edges if (v > y) != (n > y))
            if len(xs) % 2 or not self.b.edges:   # an outline with a gap, or none: no way to tell
                continue
            ends = [self.edge, *(min(self.size, max(self.edge, self.px((x, 0))[0])) for x in xs), self.size]
            for a, z in zip(ends[::2], ends[1::2]):
                if z > a:
                    self.grey = True
                    self.d.line([(a, row), (z, row)], fill=OUTSIDE)

    def box(self, pts):
        x0, y0, x1, y1 = around(pts)
        return *self.px((x0, y0)), *self.px((x1, y1))

    def text(self, text, spots, rgb, size, avoid):
        """Write at the first spot (centre, or a corner to grow away from) that covers nothing in `avoid` and no other label."""
        font = ImageFont.load_default(size)
        w, h = self.d.textlength(text, font=font) + 4, size + 2
        for x, y, sx, sy in spots:
            x, y = x + sx * w / 2, y + sy * h / 2
            box = x - w / 2, y - h / 2, x + w / 2, y + h / 2
            if box[0] > self.edge and box[1] > self.edge and box[2] < self.size and box[3] < self.size and not any(
                    box[0] < q[2] and q[0] < box[2] and box[1] < q[3] and q[1] < box[3] for q in [*avoid, *self.taken]):
                self.taken.append(box)
                self.d.text((x, y), text, font=font, fill=rgb, anchor="mm", stroke_width=2, stroke_fill=(0, 0, 0))
                return box
        return None

    def names(self, shapes, refs, parts, far=()):
        """Label parts, movable ones first, then large ones. Inside the body where no pad is covered, else off a corner, where it leaves the sides
        free to look at. A movable part always gets its name, if need be across itself. A small fixed part that no movable part connects to
        only gets one if it fits inside. Returns the other parts that found no room."""
        linked = {e.ref for _, p, q, mine in flylines(self.b, parts) if mine for e in (p, q)}
        pads = {r: [(self.box(corners(p)), p) for p in shapes[r][2]] for r in refs}
        boxes = {r: self.box(corners(shapes[r][1])) for r in refs}
        yards = {r: self.box(corners(shapes[r][0])) for r in refs}
        area = lambda q: (q[2] - q[0]) * (q[3] - q[1])
        left = []
        for r in sorted(refs, key=lambda r: (r not in parts, -area(boxes[r]), r)):
            x0, y0, x1, y1 = boxes[r]
            x0, y0, x1, y1 = max(x0, self.edge), max(y0, self.edge), min(x1, self.size), min(y1, self.size)   # the part of it in the picture
            cx, cy, rgb = (x0 + x1) / 2, (y0 + y1) / 2, MOVE if r in parts else mix(SIDE[shapes[r][0].layers[0]], .45, WHITE) if r in far else WHITE
            done, slack = None, 2 if r in parts else 0   # a short name may touch the rim of the pads of its own small part
            for size in (30, 25, 21, 18, 16, *((14, 13) if r in parts else ())):
                w, h = self.d.textlength(r, font=ImageFont.load_default(size)) + 4, size + 2
                if w > x1 - x0 or h > y1 - y0:
                    continue
                avoid = [(q[0] + slack, q[1] + slack, q[2] - slack, q[3] - slack) for o in refs for q, _ in pads[o] if area(q) < 4 * w * h] + [boxes[o] for o in refs if o != r and area(boxes[o]) < area(boxes[r])]
                fit = [(cx + i * (x1 - x0 - w) / 8, cy + j * (y1 - y0 - h) / 8, 0, 0) for i in range(-4, 5) for j in range(-4, 5)]
                if done := self.text(r, sorted(fit, key=lambda s: math.dist(s[:2], (cx, cy))), rgb, size, avoid):
                    break
            if not done and r not in parts and r not in linked and len(shapes[r][2]) < 3:
                continue
            if not done:
                x0, y0, x1, y1 = self.box(corners(shapes[r][0]))
                others = [yards[o] for o in refs if o != r]
                gap = lambda s: min((math.hypot(max(q[0] - s[0], s[0] - q[2], 0), max(q[1] - s[1], s[1] - q[3], 0)) for q in others), default=0)
                spots = sorted(((x + sx * 7, y + sy * 7, sx, sy) for x, y, sx, sy in ((x1, y0, 1, -1), (x0, y0, -1, -1), (x1, y1, 1, 1), (x0, y1, -1, 1))),
                               key=lambda s: -gap((s[0] + s[2] * 20, s[1] + s[3] * 10)))   # the corner farthest from other parts
                avoid = [q for o in refs for q, _ in pads[o]] + [boxes[o] for o in refs]
                done = next((box for a in (avoid + others, avoid) for size in (18, 15) if (box := self.text(r, spots, rgb, size, a))), None)
                if done:   # a short line ties the name to its corner
                    ends = [min(max(v, lo), hi) for v, lo, hi in (((done[0] + done[2]) / 2, x0, x1), ((done[1] + done[3]) / 2, y0, y1))]
                    self.d.line([*ends, min(max(ends[0], done[0]), done[2]), min(max(ends[1], done[1]), done[3])], fill=rgb, width=2)
            if not done and r in parts:
                done = self.text(r, [(cx, cy, 0, 0)], rgb, 16, [])
            if not done:
                left.append(r)
        return left

    def mark(self, letter, *at):
        x, y = self.px(at[:2])
        if len(at) == 4:
            x1, y1 = self.px(at[2:])
            self.d.rectangle([x, y, x1, y1], outline=(0, 0, 0), width=6)
            self.d.rectangle([x + 1, y + 1, x1 - 1, y1 - 1], outline=WHITE, width=3)
            x, y = x + 18, y + 18
        if letter == "o":
            for r, rgb, w in ((13, (0, 0, 0), 7), (11, WHITE, 3)):
                self.d.ellipse([x - r, y - r, x + r, y + r], outline=rgb, width=w)
            return
        self.d.rectangle([x - 14, y - 15, x + 14, y + 15], fill=WHITE, outline=(0, 0, 0), width=2)
        self.d.text((x, y), letter, font=ImageFont.load_default(25), fill=(0, 0, 0), anchor="mm")

    def frame(self, fence):
        for way in outline(self.b):
            self.d.line([self.px(q) for q in way], fill=WHITE, width=3)
        if fence:
            x0, y0, x1, y1 = fence
            ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
            for a, z in zip(ring, ring[1:]):
                self.dashed(a, z, FENCE, 3, 14)
        self.d.rectangle([0, 0, self.size, self.edge], fill=(0, 0, 0))
        self.d.rectangle([0, 0, self.edge, self.size], fill=(0, 0, 0))
        font = ImageFont.load_default(round(self.edge * .55))
        for axis, values in enumerate(self.ticks):
            for v in values:
                at = self.px((v, v))[axis]
                if self.edge * 1.5 < at < self.size - self.edge * .6:
                    self.d.text((at, self.edge / 2) if axis == 0 else (self.edge / 2, at), str(v), font=font, fill=WHITE, anchor="mm")


def focus(b, shapes, parts, fence):
    """The movable parts and the pads they connect to, inside the fence. The whole fence is often too large to read small parts in."""
    pts = [q for r in parts if r in shapes for q in corners(shapes[r][0])] + [e[3:5] for _, p, q, mine in flylines(b, parts) if mine for e in (p, q)]
    if not pts:
        if fence:
            return fence
        raise ValueError("give parts, a fence or a bbox to show")
    x0, y0, x1, y1 = around(pts)
    m = MARGIN_MM["placement"]
    if fence:
        x0, y0, x1, y1 = max(x0, fence[0]), max(y0, fence[1]), min(x1, fence[2]), min(y1, fence[3])
    return x0 - m, y0 - m, x1 + m, y1 + m


def hole(c, p):
    (x, y), r = c.px(p[3:5]), min(p.w, p.h) * c.k * .28
    c.d.ellipse([x - r, y - r, x + r, y + r], fill=(0, 0, 0))


def placement(c, shapes, parts, active):
    b, k = c.b, c.k
    refs = [r for r in shapes if c.sees(corners(shapes[r][0]))]
    solid = lambda r: shapes[r][0].layers[0] == active or is_hole(shapes[r][2])
    size = lambda r: -shapes[r][0].w * shapes[r][0].h
    for layer in ("B.Cu", "F.Cu"):   # parts on the other side: a thin outline, since a small model takes any filling for an obstacle
        far = [r for r in refs if not solid(r) and shapes[r][0].layers[0] == layer]
        for r in far:
            c.poly(corners(shapes[r][1]), outline=mix(SIDE[layer], .6), width=1)
    near = sorted(filter(solid, refs), key=size)   # large first, so a part inside another one stays visible
    for r in near:
        c.poly(corners(shapes[r][0]), fill=mix(SIDE[shapes[r][0].layers[0]], .35))
    for r in near:
        c.poly(corners(shapes[r][1]), fill=mix(SIDE[shapes[r][0].layers[0]], .62))
    for r in refs:
        if r in parts:
            c.poly(corners(shapes[r][0]), outline=MOVE, width=4)
    supply = lambda p: active in p.layers and (p.net in b.zone_nets or len(b.pads.get(p.net, ())) > RAIL_PADS)
    lines = flylines(b, parts)
    wanted = {id(e) for _, p, q, mine in lines if mine for e in (p, q)}
    for r in refs:
        for p in shapes[r][2]:
            rgb = PIN1 if is_pin1(b, r, p, len(shapes[r][2])) else pad_side(p)
            here = both(p) or active in p.layers
            if here:
                c.poly(corners(p), fill=rgb)
                if both(p):
                    hole(c, p)
            else:
                c.poly(corners(p), outline=rgb if id(p) in wanted or rgb == PIN1 else mix(rgb, .5), width=3 if id(p) in wanted else 1)
            if supply(p):
                (x, y), s = c.px(p[3:5]), max(2, min(5, min(p.w, p.h) * k * .2))
                c.d.ellipse([x - s, y - s, x + s, y + s], fill=POUR)
    for _, p, q, mine in sorted(lines, key=lambda l: l[3]):
        c.line(p[3:5], q[3:5], FLY if mine else DIM, 3 if mine else 1)
    left = c.names(shapes, refs, parts, {r for r in refs if not solid(r)})
    side = {"F.Cu": "front", "B.Cu": "back"}[active]
    out = [f"Placement view, seen from the front. Parts on the {side} are filled; the darker rim is the space a part needs.",
           "Red = on the front (F.Cu), blue = on the back (B.Cu)." + " Yellow outline and yellow name = a part you may move; other names = fixed." * any(r in parts for r in refs)]
    if any(not solid(r) for r in refs):
        out.append("Thin empty outline = a part on the other side of the board: it does not block this side, and its pads are hollow. Only its drilled pins and mounting holes, which are filled, block both sides." + " An empty yellow outline = a part you may move that sits on the other side." * any(r in parts and not solid(r) for r in refs))
    shows = lambda mine: any(m == mine and c.crossed(p[3:5], q[3:5]) for _, p, q, m in lines)
    drawn = [(r, p) for r in refs for p in shapes[r][2] if c.sees(corners(p))]
    ways = ["cyan = from a movable part"] * shows(True) + ["thin grey = between fixed parts"] * shows(False)
    if ways:
        out.append("Lines are straight connections between pads, not tracks: " + ", ".join(ways) + ".")
    if any(supply(p) for _, p in drawn):
        out.append("A pad with a green dot belongs to a pour or a shared supply and has no line.")
    if any(is_pin1(b, r, p, len(shapes[r][2])) for r, p in drawn):
        out.append("Magenta pad = pin 1 or cathode.")
    if any(both(p) for _, p in drawn):
        out.append("Pad with a black hole = drilled through both sides.")
    out.append("Dark = free board.")
    return out, left


def copper_view(c, shapes, parts, o, copper, layers):
    b, k, target, blockers = c.b, c.k, o["target"], (o.get("blockers") or [])[:3]
    colour = {**{l: rgb for l, rgb in zip((l for l in copper if l not in SIDE), INNER * 8)}, **SIDE}
    shown = [l for l in copper if l in layers]
    refs = [r for r in shapes if c.sees(corners(shapes[r][0]))]
    on = lambda p: both(p) or any(l in layers for l in p.layers)
    pad_rgb = lambda p: next((colour[l] for l in p.layers if l in colour), PAD)
    pours = collections.defaultdict(set)
    for net, where, pts in b.pours:
        for l in (l for l in layers if l in where or "*.Cu" in where or (l in SIDE and "F&B.Cu" in where)):
            if c.sees(pts):
                pours[net].add(l)
                for a, z in zip(pts, pts[1:] + pts[:1]):
                    c.dashed(a, z, mix(colour[l], .55), 2)
    for r in refs:
        c.poly(corners(shapes[r][0]), outline=MOVE if r in parts else (96, 98, 106), width=3 if r in parts else 1)
    for p in (p for r in refs for p in shapes[r][2] if on(p)):
        c.poly(corners(p), fill=mix(pad_rgb(p), .55))

    def tracks(which, share, least, halo=0, rim=WHITE):
        mine = [t for t in b.copper if which(t.net)]
        flat = sorted((t for t in mine if t.kind != "via" and t.layer in layers), key=lambda t: -copper.index(t.layer))   # the front ends on top
        for grow in ([2 * halo] if halo else []) + [0]:   # the whole halo first, or it cuts the track into pieces
            for t in flat:
                way = [t.points[0], *([t.mid] if t.mid else []), t.points[1]]
                for a, z in zip(way, way[1:]):
                    c.track(a, z, rim if grow else mix(colour[t.layer], share), max(round(t.size * k), least) + grow)
        for t in (t for t in mine if t.kind == "via"):
            (x, y), r = c.px(t.points[0]), max(t.size * k / 2, least)
            c.d.ellipse([x - r, y - r, x + r, y + r], fill=rim if halo else mix(PAD, max(share, .6)))
            c.d.ellipse([x - r / 2, y - r / 2, x + r / 2, y + r / 2], fill=(0, 0, 0))

    tracks(lambda n: n != target and n not in blockers, .38, 2)
    for n, (_, _, rim) in zip(blockers, TAGS):
        tracks(lambda m: m == n, 1, 5, 3, rim)
    tracks(lambda n: n == target, 1, 5, 3)
    for n, rim in [*((n, rgb) for n, (_, _, rgb) in zip(blockers, TAGS)), (target, WHITE)]:
        for p in filter(on, b.pads[n]):
            c.poly(corners(p), fill=pad_rgb(p), outline=rim, width=4)
            if both(p):
                hole(c, p)
    for n in (n for n in o.get("open") or [] if n != target and n in b.pads):
        for p, q in spanning(b.pads[n]):
            c.dashed(p[3:5], q[3:5], OPEN, 2)
    for p, q in spanning(b.pads[target]):
        c.dashed(p[3:5], q[3:5], WHITE, 3, 10)

    legend = [f"Copper view, seen from the front. White edge = {target}, the net to improve; dashed white line = the direct way between its pads."]
    c.taken += [c.box(corners(p)) for p in b.pads[target] if on(p)]   # no tag on the target's pads
    way = [c.px((p.x + (q.x - p.x) * i / 40, p.y + (q.y - p.y) * i / 40)) for p, q in spanning(b.pads[target]) for i in range(41)]
    names = len(c.taken)
    c.taken += [(x - 4, y - 4, x + 4, y + 4) for x, y in way]   # nor on the dashed line: it would hide what crosses there
    for net, (letter, word, rgb) in zip(blockers, TAGS):
        along = lambda t, f: tuple(u + (v - u) * f for u, v in zip(t.points[0], t.points[-1]))
        ways = sorted((t for t in b.copper if t.net == net and (t.kind == "via" or t.layer in layers)), key=lambda t: -math.dist(t.points[0], t.points[-1]))
        shown_at = [q for q in [*(along(t, f) for f in (.5, .25, .75, 0, 1) for t in ways), *(p[3:5] for p in b.pads[net] if on(p))] if c.sees([q, q])]
        for x, y in map(c.px, shown_at):
            box = x - 15, y - 16, x + 15, y + 16
            if box[0] > c.edge and box[1] > c.edge and box[2] < c.size and box[3] < c.size and not any(box[0] < q[2] and q[0] < box[2] and box[1] < q[3] and q[1] < box[3] for q in c.taken):
                c.d.rectangle(box, fill=(0, 0, 0), outline=rgb, width=3)
                c.d.text((x, y), letter, font=ImageFont.load_default(26), fill=WHITE, anchor="mm")
                c.taken.append(box)
                break
        else:
            letter += " (no tag: no room)" if shown_at else " (outside the picture)"
        legend.append(f"{letter}, {word} edge = {net}")
    del c.taken[names:names + len(way)]
    left = c.names(shapes, refs, parts)
    name = {SIDE["F.Cu"]: "red", SIDE["B.Cu"]: "blue", **dict(zip(INNER, ("green", "purple", "orange", "teal")))}
    legend.append("Track and pad colours: " + ", ".join(f"{name[colour[l]]} = {l}" for l in shown) + "; beige pads go through the board. Other nets are dim. Circles with a black centre are vias or drilled pins.")
    if pours:
        legend.append("Pours (dashed coloured edges, not filled in): " + "; ".join(f"{n} on {', '.join(l for l in copper if l in ls)}" for n, ls in sorted(pours.items())[:6]))
    if any(c.crossed(p[3:5], q[3:5]) for n in o.get("open") or [] if n != target and n in b.pads for p, q in spanning(b.pads[n])):
        legend.append("Dashed red lines = other nets that are not fully connected.")
    legend.append("Thin boxes = parts" + "; yellow box and name = a part you may move" * any(r in parts for r in refs) + ".")
    return legend, left


def render_to_png(board_or_path, out, options):
    """Draw one view to a PNG file and return the legend string."""
    o = json.loads(options) if isinstance(options, str) else options
    b = board_or_path if isinstance(board_or_path, Board) else Board(board_or_path)
    target, parts, fence = o.get("target"), o.get("parts") or [], o.get("fence")
    view = o.get("view") or ("copper" if target else "placement")
    copper = list(dict.fromkeys(l for s in top_blocks(b.text) if b.text.startswith("(layers", s[0]) for k in sexpr(b.text[slice(*s)])[1:] if (l := k[1]).endswith(".Cu")))
    for what, given, known in (("views", [view], SIZE), ("nets", [*([target] if target or view == "copper" else []), *(o.get("blockers") or [])], b.pads), ("parts", parts, b.poses),
                               ("layers", o.get("layers") or [], copper), ("active_layer", [o["active_layer"]] if o.get("active_layer") else [], SIDE)):
        if bad := [g for g in given if g not in known]:
            raise ValueError(f"unknown {what} {bad}")
    shapes = part_shapes(b)
    if not (crop := o.get("bbox")):
        if view == "copper":
            x0, y0, x1, y1 = around([p[3:5] for p in b.pads[target]] + [q for t in b.copper if t.net == target for q in t.points])
            m = MARGIN_MM["copper"]
            crop = x0 - m, y0 - m, x1 + m, y1 + m
        else:
            crop = focus(b, shapes, parts, fence)
    c = Canvas(b, int(o.get("size") or SIZE[view]), crop)
    if view == "copper":
        legend, left = copper_view(c, shapes, parts, o, copper, o.get("layers") or copper)
    else:
        legend, left = placement(c, shapes, parts, o.get("active_layer") or sides(b, parts)[0])
    for m in o.get("marks") or []:
        c.mark(*m)
    c.frame(fence)
    ring = fence and [(fence[i], fence[j]) for i, j in ((0, 1), (2, 1), (2, 3), (0, 3), (0, 1))]
    if fence and any(map(c.crossed, ring, ring[1:])):
        legend.append("Dashed violet frame = the area you may work in.")
    if any(c.crossed(*uv) for uv in b.edges):
        legend.append("White line = board edge.")
    if c.grey:
        legend.append("Grey area = outside the board.")
    if left:   # ponytail: at most 12, so a crowded board cannot flood the prompt
        legend.append("No room for these names: " + ", ".join(f"{r} ({b.poses[r][0]:.1f}, {b.poses[r][1]:.1f})" for r in left[:12]) + (f" and {len(left) - 12} more" if len(left) > 12 else ""))
    c.img.save(out)
    return f"x {c.x0:.1f} to {c.x0 + c.side:.1f}, y {c.y0:.1f} to {c.y0 + c.side:.1f} mm, grid every {c.step} mm\n" + "\n".join(legend)


def main(path, out, options):
    try:
        print(render_to_png(path, out, options))
    except ValueError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main(*sys.argv[1:])
