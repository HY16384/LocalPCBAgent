"""Can a vision model read our pictures? Questions on the development boards with one right answer, worked out by code.

    m2_vision.py --samples DIR     write every question with its pictures, and the answers to answers.json, to check by hand
    m2_vision.py [--yes] [--only KIND,KIND] [--scale N] [--think TOKENS] [--steps] MODEL...    time a few calls, then ask. Stops first if it would take over 10 minutes, unless --yes
"""
import base64, collections, copy, importlib.util, io, itertools, json, math, random, re, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
from PIL import Image, ImageDraw
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pcb_agent.board import Board, Pad, overlap, pad_to_track, point_to_track
from pcb_agent.project import board_file
from pcb_agent.render import around, both, corners, flylines, is_hole, part_shapes, render_to_png, spanning
from pcb_agent.tools import _segments_cross
BOARDS = ["tof", "battery-charger", "interface", "vl53l9cx", "fpga"]   # development boards only
OLD, LIMIT_S, GAP = "181d105", 600, 1.5   # the commit with the old renderer; the longest run without asking; mm beside a part that must be free
BAR = {"spot": 14, "free side": 11, "crossing": 11, "row": 9, "crowded": 10, "cleaner": 8, "copper": 8}   # set before the first run
STEPS = {"free side": "First write one short line for each side, N, E, S and W: what is right beside the yellow outline there.",   # --steps: look first, answer last
         "cleaner": "First write one short line for picture A and one for picture B: are the yellow parts in line, and do their cyan lines cross?"}
NAME = {"F.Cu": "front", "B.Cu": "back"}
TMP = Path(tempfile.mkdtemp())


# --- geometry ---

class Place:
    """One board with what its parts cover."""
    def __init__(self, b):
        self.b, self.shapes = b, part_shapes(b)
        self.small = sorted(r for r, (yard, _, pads) in self.shapes.items() if re.fullmatch(r"(R|C|L|FB|D)\d+", r or "") and len(pads) == 2 and yard.angle % 90 == 0)

    def side(self, ref):
        return self.shapes[ref][0].layers[0]

    def taken(self, side, but=()):
        """Everything that blocks this side: courtyards on it, mounting holes, and drilled pins from either side."""
        return [yard for r, (yard, _, pads) in self.shapes.items() if r not in but and (yard.layers[0] == side or is_hole(pads))] + [
            p for r, (_, _, pads) in self.shapes.items() if r not in but for p in pads if both(p)]

    def on_board(self, pt):
        x, y = pt
        return sum((v > y) != (n > y) and x < u + (y - v) * (m - u) / (n - v) for (u, v), (m, n) in self.b.edges) % 2 == 1


grow = lambda p, by: p._replace(w=p.w + 2 * by, h=p.h + 2 * by)
hit = lambda pt, boxes: any(q.covers(pt) for q in boxes)
square = lambda x, y, half: [x - half, y - half, x + half, y + half]


def moved(b, changes):
    """The board with parts moved by {ref: (dx, dy, turn)}. In memory only, and without their tracks: the placement view draws none."""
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


def legal(new, refs):
    """Moved parts stay on the board and touch no other part."""
    return all(all(new.on_board(q) for q in corners(new.shapes[r][0])) and not any(overlap(new.shapes[r][0], o) for o in new.taken(new.side(r), [r])) for r in refs)


def rows(at, least):
    """Small parts on one side, in line and at most 3 mm apart: (refs in order, the axis they share)."""
    for side, axis in itertools.product(NAME, (0, 1)):
        lines = collections.defaultdict(list)
        for r in at.small:
            if at.side(r) == side:
                yard = at.shapes[r][0]
                lines[round((yard.x, yard.y)[axis], 1), yard.angle % 180, round(min(yard.w, yard.h), 1)].append(((yard.x, yard.y)[1 - axis], r))
        for line in lines.values():
            line.sort()
            run = [line[0]]
            for now in line[1:] + [(1e9, None)]:
                if now[0] - run[-1][0] < 3:
                    run.append(now)
                    continue
                if len(run) >= least:
                    yield [r for _, r in run[:6]], axis
                run = [now]


def tangle(b, refs):
    """(length, crossings) of the connections of these parts."""
    lines = flylines(b, refs)
    mine = [l for l in lines if l[3]]
    cross = {frozenset((i, j)) for i, (n, p, q, _) in enumerate(lines) if _ for j, (m, u, v, _) in enumerate(lines) if n != m and _segments_cross(p[3:5], q[3:5], u[3:5], v[3:5])}
    return sum(math.dist(p[3:5], q[3:5]) for _, p, q, _ in mine), len(cross)


# --- questions ---

def spot_questions(what):
    """Is a spot free? Blocked: bare body of a part here, or a hole or drilled pin. Free: empty board, or over a part on the other side."""
    def make(at, rng):
        for _ in range(4000):
            side = rng.choice(list(NAME))
            here, other = at.taken(side), [(r, s) for r, s in at.shapes.items() if at.side(r) != side]
            pads = [p for _, _, ps in at.shapes.values() for p in ps if side in p.layers or both(p)]
            if what == "body":
                pool = [body for r, (yard, body, ps) in at.shapes.items() if at.side(r) == side and len(ps) >= 3 and min(body.w, body.h) > 1.2]
            elif what == "hole":
                pool = [yard for yard, _, ps in at.shapes.values() if is_hole(ps)] + [p for _, (_, _, ps) in other for p in ps if both(p)]
            elif what == "other":
                pool = [body for _, (_, body, ps) in other if not is_hole(ps) and min(body.w, body.h) > 1.2]
            else:
                pool = [yard for r, (yard, _, _) in at.shapes.items() if at.side(r) == side]
            if not pool:
                continue
            box = rng.choice(pool)
            reach = 2.5 if what == "empty" else 0
            x, y = box.x + rng.uniform(-.5, .5) * (box.w + 2 * reach), box.y + rng.uniform(-.5, .5) * (box.h + 2 * reach)
            if not at.on_board((x, y)) or what != "empty" and not grow(box, -min(.35, box.w / 4, box.h / 4)).covers((x, y)):
                continue
            if what == "body" and hit((x, y), [grow(p, .35) for p in pads]) or what in ("other", "empty") and hit((x, y), [grow(p, .6) for p in here]):
                continue
            if what == "empty" and hit((x, y), [grow(s[0], .3) for _, s in other]):
                continue
            near = min((r for r in at.small if at.side(r) == side), key=lambda r: math.dist(at.b.poses[r][:2], (x, y)), default=None)
            if not near or math.dist(at.b.poses[near][:2], (x, y)) > 8:
                continue
            crop = square(x + rng.uniform(-4, 4), y + rng.uniform(-4, 4), 7)
            yield dict(slice=what, answer="blocked" if what in ("body", "hole") else "free", choices=["free", "blocked"], key=(box.ref, side), near=near, at=(x, y),
                       pictures=[dict(view="placement", parts=[near], active_layer=side, bbox=crop, marks=[["o", x, y]])],
                       ask=f"Look at the white ring. We place parts on the {NAME[side]} of the board. Is the spot inside the ring free for a new part on the {NAME[side]}, or is it blocked "
                           f"by something that is already there? Answer free or blocked.")
    return make


def side_questions(at, rng):
    """On which side of the part is there room?"""
    refs = list(at.small)
    rng.shuffle(refs)
    for ref in refs:
        x0, y0, x1, y1 = around(corners(at.shapes[ref][0]))
        here, state = at.taken(at.side(ref), [ref]), {}
        for s, (a, c, e, f) in dict(N=(x0, y0 - GAP, x1, y0), S=(x0, y1, x1, y1 + GAP), W=(x0 - GAP, y0, x0, y1), E=(x1, y0, x1 + GAP, y1)).items():
            zone = Pad("", "", "", (a + e) / 2, (c + f) / 2, e - a, f - c, 0, [])
            spots = [(a + (e - a) * (i + .5) / 10, c + (f - c) * (j + .5) / 10) for i in range(10) for j in range(10)]
            full = sum(hit(q, here) or not at.on_board(q) for q in spots) / len(spots)
            state[s] = "free" if not full and not any(overlap(grow(zone, -.02), o) for o in here) else "blocked" if full >= .35 else "unclear"
        free = [s for s in "NESW" if state[s] == "free"]
        if "unclear" in state.values() or len(free) > 1:
            continue
        yield dict(answer=free[0] if free else "none", choices=["N", "E", "S", "W", "none"], key=ref,
                   pictures=[dict(view="placement", parts=[ref], bbox=square((x0 + x1) / 2 + rng.uniform(-2, 2), (y0 + y1) / 2 + rng.uniform(-2, 2), 6))],
                   ask=f"Look at part {ref}, the one with the yellow outline. On at most one of its four sides is there an empty strip of board, {GAP} mm wide, right beside the yellow outline. "
                       f"Parts on the other side of the board (thin empty outlines) do not matter. Which side is empty: N (up), E (right), S (down), W (left), or none?")


def crossing_questions(at, rng):
    """Which of three connections crosses line X? Small neighbouring parts are pushed around first: finished placements hardly cross."""
    walk = lambda l: [(l[1][0] + (l[2][0] - l[1][0]) * i / 40, l[1][1] + (l[2][1] - l[1][1]) * i / 40) for i in range(41)]
    apart = lambda k, l: min(math.dist(u, v) for u in walk(k) for v in walk(l))

    def clean(k, l):   # crossing well inside both lines, at a clear angle
        u, v = ([e[2][i] - e[1][i] for i in (0, 1)] for e in (k, l))
        det = u[0] * v[1] - u[1] * v[0]
        if abs(det) < math.sin(math.radians(30)) * math.hypot(*u) * math.hypot(*v):
            return False
        w = [l[1][i] - k[1][i] for i in (0, 1)]
        s, t = (w[0] * v[1] - w[1] * v[0]) / det, (w[0] * u[1] - w[1] * u[0]) / det
        return all(.4 < f * math.hypot(*e) < math.hypot(*e) - .4 for f, e in ((s, u), (t, v)))
    for _ in range(2500):
        seed = rng.choice(at.small)
        near = sorted((r for r in at.small if at.side(r) == at.side(seed) and math.dist(at.b.poses[r][:2], at.b.poses[seed][:2]) < 10), key=lambda r: math.dist(at.b.poses[r][:2], at.b.poses[seed][:2]))[:7]
        lines = [l for l in flylines(at.b, near) if l[3]]
        if len({n for n, *_ in lines}) < 4 or len(lines) > 12:
            continue
        here, change = at, {}
        for r in near:   # one at a time, each to a legal spot
            for _ in range(6):
                try_ = {**change, r: (rng.uniform(-4, 4), rng.uniform(-4, 4), rng.choice((0, 90)))}
                new = Place(moved(at.b, try_))
                if legal(new, [r]):
                    here, change = new, try_
                    break
        lines = [(n, p[3:5], q[3:5]) for n, p, q, mine in flylines(here.b, near) if mine and 2 < math.dist(p[3:5], q[3:5]) < 12]
        rng.shuffle(lines)
        for x in lines:
            others = [l for l in lines if l[0] != x[0]]
            cross, clear = [l for l in others if clean(x, l)], [l for l in others if not _segments_cross(x[1], x[2], l[1], l[2]) and apart(x, l) > .5]
            if not cross or len({l[0] for l in clear}) < 2:
                continue
            right = rng.choice(cross)
            three = [right, *rng.sample(clear, 2)]
            rng.shuffle(three)
            four = [x, *three]
            x0, y0, x1, y1 = around([q for l in four for q in l[1:3]])
            if len({l[0] for l in four}) < 4 or max(x1 - x0, y1 - y0) > 15:
                continue
            tags = []
            for l in four:   # each tag well away from every other line and tag: it must be clear which line it marks, and hide no crossing
                spots = [q for q in walk(l)[5:36] if all(math.dist(q, v) > .6 for k in lines if k is not l for v in walk(k)) and all(math.dist(q, v) > .9 for v in tags)]
                if not spots:
                    break
                tags.append(spots[len(spots) // 2])
            else:
                yield dict(answer="ABC"[three.index(right)], choices=list("ABC"), key=x[0], board=here.b,
                           pictures=[dict(view="placement", parts=near, active_layer=at.side(seed), bbox=square((x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0) / 2 + 1), marks=[[c, *q] for c, q in zip("XABC", tags)])],
                           ask="Four of the straight cyan connection lines carry a white tag: X, A, B and C. Exactly one of A, B and C crosses line X. Which one?")
                break


def row_questions(at, rng):
    """Which part has been pushed out of its row?"""
    found = list(rows(at, 4))
    for _ in range(60 * len(found)):
        refs, axis = rng.choice(found)
        refs = refs[:5]
        ref, by = rng.choice(refs), rng.choice((-1, 1)) * rng.uniform(.45, .7) * min(at.shapes[refs[0]][0].w, at.shapes[refs[0]][0].h)
        new = Place(moved(at.b, {ref: (by, 0, 0) if axis == 0 else (0, by, 0)}))
        if not legal(new, [ref]):
            continue
        x0, y0, x1, y1 = around([q for r in refs for q in corners(new.shapes[r][0])])
        yield dict(answer=ref, choices=refs, key=(ref, by > 0), slot=refs.index(ref), board=new.b,
                   pictures=[dict(view="placement", parts=refs, bbox=square((x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0, 7) / 2 + 1))],
                   ask=f"The parts with a yellow outline ({', '.join(sorted(refs))}) should stand in one straight {'column' if axis == 0 else 'row'}. One of them is out of line. Which one?")


def crowd_questions(at, rng):
    """Which of two boxes has less free board? Parts only: this view has no tracks."""
    sides = [s for s in NAME if sum(at.side(r) == s for r in at.shapes) > 8]
    x0, y0, x1, y1 = around([q for uv in at.b.edges for q in uv])
    for _ in range(3000):
        side, (w, h) = rng.choice(sides), rng.choice(((6, 3), (3, 6), (4, 4)))
        cx, cy = rng.uniform(x0, x1), rng.uniform(y0, y1)
        boxes = [(x, y, x + w, y + h) for x, y in ((cx + rng.uniform(-8, 8 - w), cy + rng.uniform(-8, 8 - h)) for _ in "AB")]
        (a, c, e, f), (g, i, j, k) = boxes
        if a < j + .5 and g < e + .5 and c < k + .5 and i < f + .5:
            continue
        spots = [[(u + w * (m + .5) / 12, v + h * (n + .5) / 12) for m in range(12) for n in range(12)] for u, v, _, _ in boxes]
        if not all(at.on_board(q) for s in spots for q in s):
            continue
        here = at.taken(side)
        full = [sum(hit(q, here) for q in s) / len(s) for s in spots]
        near = [r for r in at.small if at.side(r) == side and math.dist(at.b.poses[r][:2], (cx, cy)) < 8]
        if abs(full[0] - full[1]) < .3 or min(full) < .08 or not near:   # both boxes hold something, and the gap is wide
            continue
        yield dict(answer="AB"[full[1] > full[0]], choices=list("AB"), key=round(cx / 8),
                   pictures=[dict(view="placement", parts=near[:1], active_layer=side, bbox=square(cx, cy, 8.5), marks=[[l, *q] for l, q in zip("AB", boxes)])],
                   ask=f"Two white boxes of the same size are marked A and B. Which box is more crowded, so that less of it is free for new parts on the {NAME[side]} of the board? Answer A or B.")


def clean_questions(fault):
    """The designer's placement against the same one with a fault: same parts, same crop, no overlaps, and connections of about the same length."""
    def make(at, rng):
        lined = list(rows(at, 3))
        for _ in range(1500):
            seed = rng.choice(at.small)
            near = sorted((r for r in at.small if at.side(r) == at.side(seed) and math.dist(at.b.poses[r][:2], at.b.poses[seed][:2]) < 8), key=lambda r: math.dist(at.b.poses[r][:2], at.b.poses[seed][:2]))[:6]
            if fault == "out of line":
                if not lined:
                    return
                near, axis = rng.choice(lined)
                change = {r: (d, 0, 0) if axis == 0 else (0, d, 0) for r, d in ((r, rng.choice((-1, 1)) * rng.uniform(.3, .9)) for r in near)}
                if max(d[axis] for d in change.values()) - min(d[axis] for d in change.values()) < .8:
                    continue
            elif len(near) < 4:
                continue
            elif fault == "swapped":
                r, s = rng.sample(near, 2)
                if at.b.kinds[r] != at.b.kinds[s]:
                    continue
                (x, y, a, _), (u, v, t, _) = at.b.poses[r], at.b.poses[s]
                change = {r: (u - x, v - y, t - a), s: (x - u, y - v, a - t)}
            else:
                change = {r: (rng.uniform(-1.6, 1.6), rng.uniform(-1.6, 1.6), rng.choice((0, 0, 90))) for r in near}
            new = Place(moved(at.b, change))
            (l0, c0), (l1, c1) = tangle(at.b, near), tangle(new.b, near)
            if not l0 or not .85 < l1 / l0 < 1.15 or not legal(new, change) or (c1 <= c0 if fault == "swapped" else c1 < c0):
                continue
            x0, y0, x1, y1 = around([q for p in (at, new) for r in near for q in corners(p.shapes[r][0])]
                                    + [e[3:5] for b in (at.b, new.b) for _, p, q, mine in flylines(b, near) if mine for e in (p, q) if math.dist(e[3:5], at.b.poses[near[0]][:2]) < 9])
            picture = dict(view="placement", parts=near, bbox=square((x0 + x1) / 2, (y0 + y1) / 2, max(x1 - x0, y1 - y0) / 2 + 1))   # one crop for both
            yield dict(slice=fault, answer="A", choices=list("AB"), key=near[0], boards=[at.b, new.b], pictures=[picture, picture], length_ratio=round(l1 / l0, 2), crossings=(c0, c1),
                       ask="Pictures A and B show the same circuit with the parts with a yellow outline placed differently. Both are legal. Which layout is cleaner: parts lined up, related parts grouped, "
                           "connection lines short and not crossing? Answer A or B.")
    return make


def copper_questions(at, rng):
    """Copper view: which tagged net crosses the dashed line?"""
    b = at.b
    signal = [n for n in b.pads if n not in b.zone_nets and 2 <= len(b.pads[n]) <= 4 and b.length(n)]
    rng.shuffle(signal)
    for net in signal:
        legs = [(p[3:5], q[3:5]) for p, q in spanning(b.pads[net])]
        if not 3 < sum(math.dist(*l) for l in legs) < 20:
            continue
        line = [(a[0] + (z[0] - a[0]) * i / 80, a[1] + (z[1] - a[1]) * i / 80) for a, z in legs for i in range(81)]
        near, seen = collections.defaultdict(lambda: 99), set()
        own = [c for c in b.copper if c.net == net]
        open_ = [q for q in line if not any(point_to_track(q, c) < c.size / 2 + .3 for c in own) and not hit(q, [grow(p, .3) for p in b.pads[net]])]   # where the target itself hides nothing
        for c in b.copper:
            if c.net != net and c.net not in b.zone_nets and c.kind != "via":
                near[c.net] = min(near[c.net], min(point_to_track(q, c) for q in line) - c.size / 2)
                if any(point_to_track(q, c) < .05 for q in open_):
                    seen.add(c.net)
        for n in near:
            near[n] = min(near[n], min((pad_to_track(p, b.copper[0]._replace(points=leg)) for p in b.pads[n] for leg in legs), default=99))
        crosses, clear = [n for n in near if n in seen], [n for n, d in near.items() if .4 < d < 2]
        if crosses and len(clear) >= 2:
            nets = [rng.choice(crosses), *rng.sample(clear, 2)]
            right = nets[0]
            rng.shuffle(nets)
            picture = dict(view="copper", target=net, blockers=nets)
            if re.search(r"no tag|outside the picture", render_to_png(b, TMP / "try.png", picture)):
                continue
            main = [collections.Counter(c.layer for c in b.copper if c.net == n and c.layer).most_common(1)[0][0] for n in nets]
            yield dict(answer="ABC"[nets.index(right)], choices=list("ABC"), key=net, pictures=[picture], slice="same layer" if len(set(main)) == 1 else "mixed layers",
                       ask="Nets A, B and C are tagged and have a coloured edge. Exactly one of them crosses the dashed white line. Which one: A, B or C?")


KINDS = [("spot", [(spot_questions("body"), 5), (spot_questions("hole"), 3), (spot_questions("empty"), 4), (spot_questions("other"), 4)]), ("free side", [(side_questions, 15)]),
         ("crossing", [(crossing_questions, 15)]), ("row", [(row_questions, 12)]), ("crowded", [(crowd_questions, 12)]),
         ("cleaner", [(clean_questions("out of line"), 4), (clean_questions("swapped"), 3), (clean_questions("scattered"), 3)]), ("copper", [(copper_questions, 10)])]


def questions():
    """The same questions every time: from each board in turn, every answer about equally often, and nothing asked twice."""
    places = [(name, Place(Board(board_file(ROOT / "runs/m0/src" / name)))) for name in BOARDS]
    out = {}
    for kind, makers in KINDS:
        out[kind] = []
        for make, count in makers:
            sources, got = [(n, at.b, make(at, random.Random(f"{kind} {n}"))) for n, at in places], []
            while sources and len(got) < count:
                for s in list(sources):
                    slot = lambda q: q.get("slot", q["answer"])
                    full = lambda q: kind not in ("spot", "cleaner") and sum(slot(g) == slot(q) for g in got) >= math.ceil(count / len(q["choices"]))
                    while (q := next(s[2], None)) and (full(q) or any((g["from"], g["key"]) == (s[0], q["key"]) for g in got)):
                        pass
                    if q is None:
                        sources.remove(s)
                    elif len(got) < count:
                        got.append({"boards": [q.get("board", s[1])], **q, "from": s[0]})
            out[kind] += got
        for i, q in enumerate(out[kind]):
            q["id"] = f"{kind.replace(' ', '-')}-{i:02}"
    return out


# --- asking ---

def draw(q):
    """The pictures of a question and one legend for all of them, so that its wording cannot give the answer away."""
    pngs, legend = [], []
    for b, picture in zip(q["boards"], q["pictures"]):
        text = render_to_png(b, TMP / "q.png", picture)
        pngs.append((TMP / "q.png").read_bytes())
        legend += [l for l in text.splitlines() if l not in legend and not l.startswith("No room")]
    return pngs, "\n".join(legend)


def old_renderer():
    text = subprocess.run(["git", "show", f"{OLD}:pcb_agent/render.py"], capture_output=True, text=True, cwd=ROOT, check=True).stdout
    (TMP / "render_old.py").write_text(text)
    spec = importlib.util.spec_from_file_location("pcb_agent.render_old", TMP / "render_old.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def draw_old(m, q):
    """The same spot as the old renderer showed it, with the same ring."""
    p, b = q["pictures"][0], q["boards"][0]
    target = min(b.nets_of(q["near"]), key=lambda n: (n in b.zone_nets, len(b.pads[n])))
    legend = m.render_to_png(b, TMP / "q.png", dict(target=target, parts=p["parts"], bbox=p["bbox"], layers=[p["active_layer"]]))
    img = Image.open(TMP / "q.png")
    edge = max(24, round(46 * 640 / 896))
    x, y = (edge + (v - o) * (640 - edge) / (p["bbox"][2] - p["bbox"][0]) for v, o in zip(q["at"], p["bbox"]))
    d = ImageDraw.Draw(img)
    for r, rgb, w in ((13, (0, 0, 0), 7), (11, (255, 255, 255), 3)):
        d.ellipse([x - r, y - r, x + r, y + r], outline=rgb, width=w)
    img.save(TMP / "q.png")
    return [(TMP / "q.png").read_bytes()], legend


def enlarge(png, scale):
    """The same picture with more pixels: some servers give a larger picture more tokens."""
    if scale == 1:
        return png
    img, buf = Image.open(io.BytesIO(png)), io.BytesIO()
    img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS).save(buf, "PNG")
    return buf.getvalue()


image = lambda png: {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()}}


def content(pngs, legend, ask, steps=None):
    parts = []
    for name, png in zip("AB" if len(pngs) > 1 else " ", pngs):
        parts += [{"type": "text", "text": f"Picture {name}:"}] * (len(pngs) > 1) + [image(png)]
    return parts + [{"type": "text", "text": f"{legend}\n\n{ask}\n" + (f"{steps} Then end with JSON" if steps else "Reply with JSON only") + ": {\"answer\": \"...\"}"}]


def ask(model, parts, limit=80, think=0):
    """(answer, seconds, prompt tokens, tokens written, whether it was cut off). `think` is the room for thinking, in tokens."""
    body = dict(model=model, messages=[{"role": "user", "content": parts}], reasoning_effort="medium" if think else "none", max_tokens=limit + think, temperature=0)
    t = time.monotonic()
    req = urllib.request.Request("http://localhost:11434/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        d = json.load(r)
    c = d["choices"][0]
    return c["message"]["content"] or "", time.monotonic() - t, d["usage"]["prompt_tokens"], d["usage"]["completion_tokens"], c["finish_reason"] == "length"


def said(q, reply):
    text = (re.findall(r'"answer"\s*:\s*"?([^"}]*)', reply) or [reply if len(reply) < 20 else "?"])[-1].strip().lower()   # working without an answer is no answer
    return next((c for c in q["choices"] if text == c.lower()), next((c for c in q["choices"] if re.match(rf"{re.escape(c.lower())}\b", text)), "?"))


def calls(every):
    """(kind, question, right answer, pictures and legend) for each request. A pair is asked in both orders."""
    old = old_renderer()
    for kind, qs in every.items():
        for q in qs:
            pngs, legend = draw(q)
            yield kind, q, q["answer"], pngs, legend
            if kind == "cleaner":
                yield kind, q, "B", pngs[::-1], legend
        if kind == "spot":
            for q in qs:
                yield "spot, old", q, q["answer"], *draw_old(old, q)


def run(model, todo, yes, label="", think=0, steps=False):
    print(f"\n== {model}", flush=True)
    ask(model, [{"type": "text", "text": "Say ok."}])   # load it
    one, two = next(c for c in todo if len(c[3]) == 1), next((c for c in todo if len(c[3]) == 2), None)
    for c in filter(None, (one, two) if not think else ()):
        q = c[1]
        for size in (640, 896):
            pngs, legend = draw({**q, "pictures": [{**p, "size": size} for p in q["pictures"]]})
            _, s, n, *_ = ask(model, content(pngs, legend, q["ask"]))
            print(f"  {len(pngs)} picture(s) at {size} px: {n} prompt tokens, {s:.1f} s", flush=True)
    how = dict(limit=170 if steps else 80, think=think)
    tried = [ask(model, content(c[3], c[4], c[1]["ask"], STEPS.get(c[0]) if steps else None), **how) for c in todo[1::max(1, len(todo) // 5)][:3 if think else 5]]
    secs = [t[1] for t in tried]
    if think:
        print(f"  tried: {[(round(t[1], 1), t[3], 'cut off' if t[4] else 'finished') for t in tried]} (seconds, tokens written)", flush=True)
    guess = sum(secs) / len(secs) * len(todo)
    print(f"  {len(todo)} calls, about {guess / 60:.1f} min", flush=True)
    if guess > LIMIT_S and not yes:
        sys.exit("  over 10 minutes: run again with --yes")
    out = ROOT / "runs/step-a" / f"probe-{re.sub(r'[^a-zA-Z0-9.]+', '-', model)}{label}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for kind, q, right, pngs, legend in todo:
        reply, s, n, wrote, cut = ask(model, content(pngs, legend, q["ask"], STEPS.get(kind) if steps else None), **how)
        rows.append(dict(kind=kind, id=q["id"], slice=q.get("slice"), right=right, said=said(q, reply), ok=said(q, reply) == right, seconds=round(s, 1), tokens=n, wrote=wrote, cut=cut, reply=reply[:600], board=q["from"]))
    out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    for kind, group in itertools.groupby(rows, key=lambda r: r["kind"]):
        group = list(group)
        good, of = sum(r["ok"] for r in group), len(group)
        if kind == "cleaner":   # right both ways round, so always saying A earns nothing
            both_ways = collections.Counter(r["id"] for r in group if r["ok"])
            good, of = sum(n == 2 for n in both_ways.values()), of // 2
        bar = BAR.get(kind)
        parts = collections.defaultdict(list)
        for r in group:
            parts[r["slice"]].append(r["ok"])
        print(f"  {kind:10} {good:2}/{of}" + (f"  bar {bar}: {'PASS' if good >= bar else 'FAIL'}" if bar else "  (old renderer, for comparison)") + f"  {sum(r['seconds'] for r in group) / len(group):.1f} s each"
              + f"  said {dict(collections.Counter(r['said'] for r in group))}" + (f"  by slice {({k: f'{sum(v)}/{len(v)}' for k, v in parts.items()})}" if None not in parts else ""), flush=True)
    if any(r["cut"] for r in rows):
        print(f"  cut off before answering: {sum(r['cut'] for r in rows)}/{len(rows)}")
    print(f"  {sum(r['seconds'] for r in rows) / 60:.1f} min in all; every answer in {out.relative_to(ROOT)}", flush=True)
    subprocess.run(["ollama", "stop", model], capture_output=True)


def main(args):
    only = args.pop(args.index("--only") + 1).split(",") if "--only" in args else None
    scale = float(args.pop(args.index("--scale") + 1)) if "--scale" in args else 1
    think = int(args.pop(args.index("--think") + 1)) if "--think" in args else 0
    flags = {a for a in args if a.startswith("--")}
    names = [a for a in args if not a.startswith("--")]
    every = {k: v for k, v in questions().items() if not only or k in only}
    for k, v in every.items():
        print(f"{k:10} {len(v):2} {dict(collections.Counter(str(q.get('slot', q['answer'])) for q in v))} boards {dict(collections.Counter(q['from'] for q in v))}", flush=True)
    todo = [(kind, q, right, [enlarge(p, scale) for p in pngs], legend) for kind, q, right, pngs, legend in calls(every)]
    if "--samples" in flags:
        out = Path(names[0])
        out.mkdir(parents=True, exist_ok=True)
        answers = {}
        for i, (kind, q, right, pngs, legend) in enumerate(todo):
            name = f"old-{q['id']}" if "old" in kind else q["id"] + ("-swapped" if right == "B" and kind == "cleaner" else "")
            for letter, png in zip("AB" if len(pngs) > 1 else [""], pngs):
                (out / f"{name}{letter and '-' + letter}.png").write_bytes(png)
            (out / f"{name}.txt").write_text(f"{q['ask']}\n\n{legend}\n")
            answers[name] = {k: q.get(k) for k in ("slice", "from", "length_ratio", "crossings")} | {"answer": right}
        (out / "answers.json").write_text(json.dumps(answers, indent=1))
        return
    for model in names:
        run(model, todo, "--yes" in flags, (f"-x{scale:g}" if scale != 1 else "") + ("-" + "-".join(only).replace(" ", "-") if only else "") + (f"-think{think}" if think else "") + "-steps" * ("--steps" in flags), think, "--steps" in flags)


if __name__ == "__main__":
    main(sys.argv[1:])
