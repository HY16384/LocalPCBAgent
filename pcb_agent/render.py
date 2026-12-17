"""Draw one net and what is in its way, large enough for a small vision model. Prints the legend.

    python -m pcb_agent.render BOARD.kicad_pcb OUT.png '{"target": NET, "blockers": [NET], "parts": [REF], "bbox": [x0, y0, x1, y1], "layers": ["F.Cu"]}'

Only "target" is needed. A local model sees an image as a few hundred patches, so names are replaced by large tags, the crop is tight
and other copper is dim.
"""
import json
import math
import sys

from PIL import Image, ImageDraw, ImageFont

from .board import Board, outline, sexpr, top_blocks

SIZE, MARGIN_MM, EDGE = 640, 2.5, 33
TARGET, BLOCKERS = ("cyan", (0, 235, 255)), [("orange", (255, 150, 0)), ("lime", (150, 255, 0)), ("magenta", (255, 70, 220))]
PART, BACK, TRACK, PAD = (255, 230, 0), (16, 18, 24), (78, 82, 92), (112, 104, 88)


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


def render_to_png(board_or_path, out, options):
    """Render one net and its blockers to a PNG file and return the legend string."""
    o = json.loads(options) if isinstance(options, str) else options
    b = board_or_path if isinstance(board_or_path, Board) else Board(board_or_path)
    size = int(o.get("size") or SIZE)
    sc = size / 896
    edge = max(24, round(46 * sc))
    target, blockers, parts = o["target"], (o.get("blockers") or [])[:len(BLOCKERS)], o.get("parts") or []
    copper = list(dict.fromkeys(l for _, n in ((0, sexpr(b.text[slice(*s)])) for s in top_blocks(b.text) if b.text.startswith("(layers", s[0])) for k in n[1:] if (l := k[1]).endswith(".Cu")))
    for what, given, known in (("nets", [target, *blockers], b.pads), ("parts", parts, b.poses), ("layers", o.get("layers") or [], copper)):
        if bad := [g for g in given if g not in known]:
            raise ValueError(f"unknown {what} {bad}")
    layers = o.get("layers") or copper
    pts = [(p.x, p.y) for p in b.pads[target]] + [q for c in b.copper if c.net == target for q in c.points]
    x0, y0, x1, y1 = o.get("bbox") or (min(x for x, _ in pts) - MARGIN_MM, min(y for _, y in pts) - MARGIN_MM, max(x for x, _ in pts) + MARGIN_MM, max(y for _, y in pts) + MARGIN_MM)
    side, cx, cy = max(x1 - x0, y1 - y0), (x0 + x1) / 2, (y0 + y1) / 2
    x0, y0 = cx - side / 2, cy - side / 2
    k = (size - edge) / side
    img = Image.new("RGB", (size, size), BACK)
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default(max(12, round(34 * sc)))
    small = ImageFont.load_default(max(10, round(26 * sc)))
    tiny = ImageFont.load_default(max(10, round(22 * sc)))
    px = lambda q: (edge + (q[0] - x0) * k, edge + (q[1] - y0) * k)
    step = next(s for s in (1, 2, 5, 10, 20, 50, 100) if side / s <= 10)
    grid = [[v * step for v in range(math.ceil(a / step), math.floor((a + side) / step) + 1)] for a in (x0, y0)]
    for v in grid[0]:
        d.line([px((v, y0)), px((v, y0 + side))], fill=(44, 48, 60), width=max(1, round(2 * sc)))
    for v in grid[1]:
        d.line([px((x0, v)), px((x0 + side, v))], fill=(44, 48, 60), width=max(1, round(2 * sc)))

    hollow_sub = max(3, round(8 * sc))
    min_w = max(5, round(12 * sc))
    min_via_r = max(5, round(10 * sc))

    def line(a, z, w, rgb, hollow=False):
        d.line([px(a), px(z)], fill=rgb, width=w)
        for q in (px(a), px(z)):
            d.ellipse([q[0] - w / 2, q[1] - w / 2, q[0] + w / 2, q[1] + w / 2], fill=rgb)
        if hollow:
            line(a, z, max(1, w - hollow_sub), BACK)

    def tracks(net, rgb):   # solid on the top layer, hollow on the others
        mine = [c for c in b.copper if (c.net == net if net else c.net not in (target, *blockers))]
        for c in sorted((c for c in mine if c.kind != "via" and c.layer in layers), key=lambda c: c.layer == copper[0]):
            way = [c.points[0], *([c.mid] if c.mid else []), c.points[1]]
            for a, z in zip(way, way[1:]):
                line(a, z, max(round(c.size * k), min_w if net else 2), rgb, bool(net) and c.layer != copper[0])
        for c in (c for c in mine if c.kind == "via"):
            (x, y), r = px(c.points[0]), max(c.size * k / 2, min_via_r if net else 3)
            d.ellipse([x - r, y - r, x + r, y + r], fill=rgb)
            d.ellipse([x - r / 2, y - r / 2, x + r / 2, y + r / 2], fill=(255, 255, 255) if net else BACK)
    shown = lambda p: "*.Cu" in p.layers or any(l in layers for l in p.layers)
    for p in (p for ps in [*b.pads.values(), b.loose] for p in ps if shown(p)):
        d.polygon([px(q) for q in corners(p)], fill=PAD)
    tracks(None, TRACK)
    for way in outline(b):
        d.line([px(q) for q in way], fill=(235, 235, 235), width=max(2, round(5 * sc)))
    legend = [f"{TARGET[0]} = {target}, the net to improve: pads outlined in white, dashed white line = the direct way between them"]
    for (name, rgb), net in zip(BLOCKERS, blockers):
        tracks(net, rgb)
    tracks(target, TARGET[1])
    for p in b.pads[target]:
        d.polygon([px(q) for q in corners(p)], fill=TARGET[1], outline=(255, 255, 255), width=max(2, round(5 * sc)))
    for (_, rgb), net in zip(BLOCKERS, blockers):
        for p in b.pads[net]:
            d.polygon([px(q) for q in corners(p)], fill=rgb)
    dash_px = max(7, round(14 * sc))
    for p, q in spanning(b.pads[target]):
        n = max(2, round(math.dist(p[3:5], q[3:5]) * k / dash_px))
        at = lambda i: px((p.x + (q.x - p.x) * i / n, p.y + (q.y - p.y) * i / n))
        for i in range(0, n, 2):
            d.line([at(i), at(min(i + 1, n))], fill=(255, 255, 255), width=max(2, round(4 * sc)))

    placed = []
    box_h = max(18, round(42 * sc))
    pad_x = max(4, round(8 * sc))
    r_step, r_max = max(12, round(24 * sc)), max(100, round(200 * sc))

    def tag(text, at, rgb):   # the nearest free spot, so tags never hide each other
        w = d.textlength(text, font=font) + 2 * pad_x
        for r, a in [(0, 0)] + [(r, a) for r in range(r_step, r_max, r_step) for a in range(0, 360, 45)]:
            x, y = at[0] + r * math.cos(math.radians(a)) - w / 2, at[1] + r * math.sin(math.radians(a)) - box_h / 2
            box = (x, y, x + w, y + box_h)
            if edge < x and x + w < size and edge < y and y + box_h < size and not any(box[0] < q[2] and q[0] < box[2] and box[1] < q[3] and q[1] < box[3] for q in placed):
                placed.append(box)
                d.rectangle(box, fill=rgb, outline=(0, 0, 0), width=2)
                d.text((x + pad_x, y), text, font=font, fill=(0, 0, 0))
                return
    inside = lambda q: x0 < q[0] < x0 + side and y0 < q[1] < y0 + side
    off_x, off_y = round(16 * sc), round(24 * sc)
    for i, ref in enumerate((r for r in parts if inside(b.poses[r][:2])), 1):
        own = [q for ps in [*b.pads.values(), b.loose] for p in ps if p.ref == ref for q in corners(p, .12)]
        a, z = px((min(x for x, _ in own), min(y for _, y in own))), px((max(x for x, _ in own), max(y for _, y in own)))
        d.rectangle([*a, *z], outline=PART, width=max(2, round(5 * sc)))
        tag(str(i), (z[0] + off_x, a[1] - off_y), PART)   # off the corner, so the space beside each side stays visible
        legend.append(f"yellow box {i} = part {ref}, which you may move")
    for (name, rgb), net, letter in zip(BLOCKERS, blockers, "ABC"):
        spots = sorted((math.dist(*c.points) if c.kind != "via" else 0, px(tuple(sum(v) / len(c.points) for v in zip(*c.points)))) for c in b.copper
                       if c.net == net and inside(tuple(sum(v) / len(c.points) for v in zip(*c.points))))
        spots = spots or [(0, px(p[3:5])) for p in b.pads[net] if inside(p[3:5])]
        if spots:
            tag(letter, spots[-1][1], rgb)
        legend.append(f"{name} {letter} = {net}" + ("" if spots else " (outside the picture)"))
    d.rectangle([0, 0, size, edge], fill=(0, 0, 0))
    d.rectangle([0, 0, edge, size], fill=(0, 0, 0))
    tick_pad = round(20 * sc)
    for v in grid[0]:
        x = px((v, 0))[0]
        if edge + tick_pad < x < size - tick_pad:
            d.text((x, edge / 2), str(v), font=small, fill=(255, 255, 255), anchor="mm")
    for v in grid[1]:
        y = px((0, v))[1]
        if edge + tick_pad < y < size - round(15 * sc):
            d.text((edge / 2, y), str(v), font=small if v < 100 else tiny, fill=(255, 255, 255), anchor="mm")
    img.save(out)
    legend.append(f"solid tracks are on {copper[0]}, hollow ones on other layers; dots with a white centre are vias; grey = other nets and pads; dark = free; white line = board edge")
    return f"x {x0:.1f} to {x0 + side:.1f}, y {y0:.1f} to {y0 + side:.1f} mm, grid every {step} mm\n" + "\n".join(legend)


def main(path, out, options):
    try:
        print(render_to_png(path, out, options))
    except ValueError as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main(*sys.argv[1:])
