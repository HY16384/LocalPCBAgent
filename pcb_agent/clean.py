"""How tidy a placement is, in mm of track, so it can be added to the length. Lower is better. No tracks are looked at: a search can call it
before anything is routed, and the Board Score adds the same penalty to the routed length.

crossings    connections of these parts that cross another connection
out_of_line  small parts that stand beside another one without sharing a centre line or an edge with it (0 to 1 each)
stray_mm     how far parts without a signal, such as decoupling capacitors, are from the supply pin they serve: no other length counts that.
             The pin is the one the spec's `decouple` names (`owners`), or else the nearest of any IC on that supply
"""
import collections
import itertools
import math

from .board import RAIL_PADS, flylines, ideal_length, segments_cross

WEIGHTS = {"crossings": 1.0, "out_of_line": 1.5, "stray_mm": 1.0}   # mm of track each is worth: the smallest that pass scripts/clean_check.py on its tuning boards
NEAR, SLACK, FULL = 2.5, .05, .3   # parts this close stand beside each other; an offset up to SLACK is in line, from FULL it counts in full (mm)


def terms(b, refs, owners=None):
    refs = {r for r in refs if r in b.poses}
    pads = collections.defaultdict(list)
    for p in (p for ps in [*b.pads.values(), b.loose] for p in ps):
        pads[p.ref].append(p)
    lines = flylines(b, refs)
    ours, rest = [k for k in lines if k[3]], [k for k in lines if not k[3]]
    crossings = sum(k[0] != l[0] and segments_cross(k[1][3:5], k[2][3:5], l[1][3:5], l[2][3:5]) for k, l in itertools.chain(itertools.combinations(ours, 2), itertools.product(ours, rest)))
    small = [y for r, y in b.yards.items() if len(pads[r]) == 2]
    return {"crossings": crossings, "out_of_line": round(sum(_out_of_line(y, small) for y in small if y.ref in refs), 3),
            "stray_mm": round(sum(_stray(b, pads[r], pads, (owners or {}).get(r)) for r in refs if len(pads[r]) == 2), 3)}


def _out_of_line(a, small):
    """Compare the part with the nearest one on each of its sides. Parts of the same size and direction should form a grid, so both axes count.
    Between unlike parts one axis is enough: a ring of parts around an IC, or a corner, is fine. So is a part that stands alone."""
    c, s, sides = math.cos(math.radians(a.angle)), math.sin(math.radians(a.angle)), {}
    for o in small:
        turn = (o.angle - a.angle) % 180
        if o.ref == a.ref or o.layers != a.layers or math.dist(a[3:5], o[3:5]) > NEAR + a.w + a.h + o.w + o.h or min(turn % 90, 90 - turn % 90) > 1:
            continue
        x, y = o.x - a.x, o.y - a.y
        at, size = (x * c - y * s, x * s + y * c), (o.w, o.h) if min(turn, 180 - turn) < 45 else (o.h, o.w)
        for i in (0, 1):   # beside it along one axis, and facing it on the other
            j = 1 - i
            gap = abs(at[i]) - ((a.w, a.h)[i] + size[i]) / 2
            if -.1 < gap <= NEAR and abs(at[j]) < ((a.w, a.h)[j] + size[j]) / 2:
                half = ((a.w, a.h)[j] - size[j]) / 2
                off = min(abs(at[j]), abs(at[j] - half), abs(at[j] + half))
                alike = min(turn, 180 - turn) < 45 and abs(a.w - o.w) < .1 and abs(a.h - o.h) < .1
                sides[i, at[i] > 0] = min(sides.get((i, at[i] > 0), (99, 0, 0)), (gap, off, alike))
    cost = lambda off: min(1, max(0, off - SLACK) / (FULL - SLACK))
    mean = lambda v: sum(v) / len(v)
    axes = lambda keep: [mean(v) for axis in (0, 1) if (v := [cost(off) for (i, _), (_, off, alike) in sides.items() if i == axis and keep(alike)])]
    return mean(v) if (v := axes(bool)) else min(axes(lambda _: True), default=0)


def owned(b, own, pads, owner):
    """(a part's pad, the owner's pad) for every pad of its owner ("U4", or one pin, "U4.5") on a net they share other than ground."""
    ref, _, pin = (owner, "", "") if owner in pads else owner.rpartition(".")
    nets = {p.net: p for p in own if p.net}
    nets.pop(max(nets, key=lambda n: len(b.pads[n])), None) if len(nets) > 1 else None   # ground has more pads
    return [(nets[q.net], q) for q in pads.get(ref, ()) if q.net in nets and pin in ("", q.name)]


def served(b, own, pads, owner=None):
    """The (own pad, supply pad) pairs whose shortest distance counts as stray. They follow from the nets and never from where parts stand."""
    if owner:
        return owned(b, own, pads, owner)
    named = [p for p in own if p.net]
    if len(named) < 2 or any(p.net not in b.zone_nets and 2 <= len(b.pads[p.net]) <= RAIL_PADS for p in named):
        return []
    p = min(named, key=lambda p: (len(b.pads[p.net]), p.net))   # the supply: ground has more pads
    return [(p, q) for q in b.pads[p.net] if len(pads[q.ref]) > 2]


def _stray(b, own, pads, owner=None):
    far = [math.dist(p[3:5], q[3:5]) for p, q in served(b, own, pads, owner)]
    return min(far) if owner else min(far, default=0)   # an owner without a shared supply is a mistake in the spec


def penalty(b, refs, weights=WEIGHTS, owners=None):
    return sum(weights[k] * v for k, v in terms(b, refs, owners).items())


def ideal(b, refs):
    """Shortest possible length of the signal nets on these parts."""
    return sum(ideal_length(b.pads[n]) for n, ps in sorted(b.pads.items()) if n not in b.zone_nets and len(ps) > 1 and any(p.ref in refs for p in ps))


def placement_cost(b, refs, weights=WEIGHTS, owners=None):
    """The last tier of the Board Score before routing: ideal length instead of routed length and vias."""
    return ideal(b, refs) + penalty(b, refs, weights, owners)
