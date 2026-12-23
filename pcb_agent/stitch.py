"""The last step on a finished board: join what is still open to its pour, with short tracks and vias. No model, and no score.

It only acts on connections the DRC lists as open on a net with a pour, so a clean board stays as it is. The DRC also judges every tap: one stays only if
it leaves fewer connections open and no kind of error more often, `starved_thermal` included. Open signals are not its job.
The result is a new folder. To reroute later, go on from the board that went in: then no stitching via is in the way, and none has to be told from the board's own.
"""
import collections
import math
import re

from .board import Copper, inside, point_to_track
from .evaluate import drc, errors, filled
from .project import copy_project
from .tools import Tools

RINGS, TRIES, GRID = (0, .5, 1, 1.6, 2.4), 6, 24   # RINGS: mm beyond the nearest place for a via. TRIES: DRCs per open end. GRID: points tried along a piece's longer side
KEEP_OFF = .5   # mm between two vias tried for the same piece


def pour_faults(t, d):
    """The open connections on nets with a pour, as the DRC gives them."""
    net = lambda u: (re.search(r"\[(.+?)\] (?:of|on) ", u["items"][0]["description"]) or [0, None])[1]
    return [(net(u), u) for u in d["unconnected_items"] if net(u) in t.board.zone_nets]


def faults(d):
    """DRC errors by type, and starved pads even where the project only warns of them."""
    return errors(d) + collections.Counter(v["type"] for v in d["violations"] if v["type"] == "starved_thermal" and v["severity"] != "error")


def _pieces(t, net, fills):
    """A via for each loose piece of the net's pours, where filled copper of the net lies on another layer too: [[via], ...], the largest piece and the roomiest place first."""
    others = [p for ps in [*t.board.pads.values(), t.board.loose] for p in ps if p.net != net]
    mine = [(layer, w, joined) for n, layers in fills if n == net for layer, ways in layers.items() for w, joined in reversed(ways)]
    size, _ = t.classes.via(net)
    room = lambda v, w: min(point_to_track(v, Copper(None, "", "edge", e, None, None, 0, False)) for e in zip(w, w[1:] + w[:1]))
    for layer, w, joined in mine:
        if joined:
            continue
        xs, ys = zip(*w)
        step, spots = max(max(xs) - min(xs), max(ys) - min(ys)) / GRID, []
        for i in range(GRID + 1):
            for j in range(GRID + 1):
                v = round(min(xs) + i * step, 4), round(min(ys) + j * step, 4)
                if v[1] <= max(ys) and v[0] <= max(xs) and inside(v, w) and t.scope.inside(v) and any(l != layer and inside(v, o) for l, o, _ in mine) and t._via_fits(t.board, net, v, others):
                    spots.append((-min(room(v, w), size), v))   # past its own size more room is no gain
        picked = []
        for _, v in sorted(spots):
            if len(picked) < TRIES and all(math.dist(v, q) >= KEEP_OFF for q in picked):
                picked.append(v)
        yield [[Copper(None, net, "via", (v,), None, None, size, False)] for v in picked]


def _ends(t, net, u):
    """Taps for each pad, track or via the DRC names at the two ends of an open connection."""
    b = t.board
    others = [p for ps in [*b.pads.values(), b.loose] for p in ps if p.net != net]
    size, _ = t.classes.via(net)
    for i in u["items"]:
        if m := re.search(r"[Pp]ad (\S+) \[.*?\] of (\S+)", i["description"]):
            yield [tap for p in b.pads[net] if (p.name, p.ref) == (m[1], m[2]) for tap in t._taps_at(b, net, p, RINGS, TRIES)][:TRIES]
        elif not i["description"].startswith("Zone "):
            at = i["pos"]["x"], i["pos"]["y"]
            c = min((c for c in b.copper if c.net == net), key=lambda c: point_to_track(at, c), default=None)
            if c and c.kind != "via":   # a via straight on the track's end needs no track of its own
                yield [[Copper(None, net, "via", (v,), None, None, size, False)] for v in c.points if t.scope.inside(v) and t._via_fits(b, net, v, others)
                       and any(n == net and {*layers} - {c.layer} and inside(v, pts) for n, layers, pts in b.pours)]


def stitch(folder, out, spec=None):
    """`folder`'s board with its pours joined, in `out`: how many openings of pours there were and are, the copper added, and what stays open."""
    copy_project(folder, out)
    t = Tools(out, spec)
    d = drc(t.pcb)
    first = found = len(pour_faults(t, d))
    added, opens = [], lambda d: len(d["unconnected_items"])

    def keep(taps):
        """Draw the first of these taps the DRC likes."""
        nonlocal d
        before = t.board.text
        for tap in taps:
            t.pcb.write_text(t._drawn(before, tap))
            now = drc(t.pcb)
            if opens(now) < opens(d) and not faults(now) - faults(d):
                d = now
                t.reload()
                added.extend(tap)
                return True
        t.pcb.write_text(before)

    done = False
    while not done:   # each tap that helps changes what is open, so look again after it
        done, tried = True, set()
        opened = pour_faults(t, d)
        fills = filled(t.pcb, 0) if any(i["description"].startswith("Zone ") for _, u in opened for i in u["items"]) else []
        for net, u in opened:
            groups = [*_ends(t, net, u)]
            if net not in tried and any(i["description"].startswith("Zone ") for i in u["items"]):
                groups += _pieces(t, net, fills)   # all loose pieces of the net: the DRC does not say which one it means
                tried.add(net)
            if any(keep(g) for g in groups):
                done = False
                break
    left = [" <-> ".join(i["description"] for i in u["items"]) for _, u in pour_faults(t, d)]
    return dict(before=first, after=len(left), vias=[(c.net, c.points[0]) for c in added if c.kind == "via"], tracks=sum(c.kind != "via" for c in added), left=left,
                other_open=opens(d) - len(left), errors=dict(faults(d)))
