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
import math
import random
import time

from . import clean
from .policies import Scripted
from .tools import _free_spots

GRID, SETTLE_MM, INSET_MM = .25, (3, 8), 1   # a part is put on this grid; a kick that lands a part on another one moves it to the nearest free spot this close
STEPS, T0, T1, KICK_T = 30000, 20, .2, .1   # anneal steps per round, start and end temperature (mm of cost), and the start temperature after a kick (times T0)
ROUNDS = 4   # rounds after the first: a fresh restart (plain search), or a kick on the best routed layout and a cooler anneal
CHANNEL_MM = .3   # room left between a part's pads and other copper beyond the full clearance, so the router can get out: check 1 refused 9 of 10 layouts without it
snap = lambda v: round(v / GRID) * GRID


class Inset:
    """The scope with its box shrunk by INSET_MM, so the router has room inside it; never past where the parts start."""
    def __init__(self, scope, b, refs):
        pads = [(p.x, p.y) for ps in [*b.pads.values(), b.loose] for p in ps if p.ref in refs]
        x0, y0, x1, y1 = scope.allowed_bbox or (-1e9, -1e9, 1e9, 1e9)
        self.box = [min(x0 + INSET_MM, *(p[0] for p in pads)), min(y0 + INSET_MM, *(p[1] for p in pads)),
                    max(x1 - INSET_MM, *(p[0] for p in pads)), max(y1 - INSET_MM, *(p[1] for p in pads))]

    def inside(self, pt):
        return self.box[0] <= pt[0] <= self.box[2] and self.box[1] <= pt[1] <= self.box[3]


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


def _turn(u, v, turn):   # the way moved() turns a pad about its part
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    return u * c + v * s, -u * s + v * c


class Search:
    def __init__(self, t, refs, weights=clean.WEIGHTS):
        self.t, self.refs, self.w, self.own, self.classes = t, list(refs), weights, t.scope.allowed_nets, Roomy(t.classes)
        gone = {c.span: c for c in t.board.copper if c.net in self.own and not c.locked}
        gone.update({c.span: c for r in refs for c in t.board.local_zone_copper(r)})
        with t._scratch() as s:
            s.write(t.board.without(list(gone.values())))
            self.b = s.board
        b, count = self.b, collections.Counter(p.ref for ps in [*self.b.pads.values(), self.b.loose] for p in ps)
        self.small = [r for r in self.refs if count[r] == 2]
        self.ics = [r for r in self.refs if count[r] > 2]
        big = max(b.pads, key=lambda n: len(b.pads[n]))   # ground: everything shares it
        self.cluster = {ic: [] for ic in self.ics}
        for r in self.small:   # a small part goes with the IC it shares most nets with, then the nearest one
            shared = lambda ic: (len((b.nets_of(r) & b.nets_of(ic)) - {big}), -math.dist(b.poses[r][:2], b.poses[ic][:2]))
            if self.ics and shared(ic := max(self.ics, key=shared))[0]:
                self.cluster[ic].append(r)
        self.scope = Inset(t.scope, b, self.refs)
        self.box = self.scope.box

    def centre(self, lay, r):
        x, y = self.b.poses[r][:2]
        dx, dy, turn = lay.get(r, (0, 0, 0))
        return (x + dx, y + dy), turn

    def legal(self, lay, refs, roomy=True):
        """Each part in refs is free of the board, its copper, and every other part where the layout puts it; with a routing channel unless roomy is False."""
        for r in refs:
            if not self._spot(lay, r, 0, roomy):
                return False
        return True

    def _spot(self, lay, r, radius, roomy):
        want, turn = self.centre(lay, r)
        placed = tuple((o, *self.centre(lay, o)) for o in lay if o != r)
        return _free_spots(self.b, r, want, turn, radius, self.own, self.classes if roomy else self.t.classes, self.scope, placed=placed, tries=1)

    def cost(self, lay):
        return clean.placement_cost(moved(self.b, lay), self.refs, self.w)

    def terms(self, lay):
        return clean.terms(moved(self.b, lay), self.refs)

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
            (cx, cy), _ = self.centre(lay, r)
            angle = op.get("angle", 0) if kind == "turn_cluster" else 0
            dx, dy = (op.get("dx", 0), op.get("dy", 0)) if kind == "shift_cluster" else (0, 0)
            if kind == "turn_cluster" and angle % 90 or not all(isinstance(v, (int, float)) and abs(v) <= 10 for v in (dx, dy)):
                raise ValueError("angle must be 90, 180 or 270; dx and dy at most 10 mm")
            group = [r, *self.cluster[r]]
            for m in group:
                (x, y), turn = self.centre(lay, m)
                u, v = _turn(x - cx, y - cy, angle)
                self._set(lay, m, (cx + u + dx, cy + v + dy), turn + angle)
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

    def settle(self, lay, refs, before=None):
        """A kicked part may stand closer than the channel, as parts of the start do, but must pass the edit tools' own check. A part that does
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
    """Arms 2-4. Round 0: anneal from the start and route the best layout. Then ROUNDS rounds, each routed if it is new:
    plain search anneals afresh from the start; with a kick source, the kick is applied to the best routed board and annealed cooler.
    Every layout is one transaction, tried on the best board. Then Scripted polishes the best board until it runs out of ideas or time."""
    limits = dict(max_non_improving=10 ** 6, stall_limit=10 ** 6, transactions=10 ** 6)   # this policy goes back to the best board itself

    def __init__(self, seed=0, kick=None, seconds=900, rounds=ROUNDS, steps=STEPS):
        self.seed, self.kick, self.seconds, self.rounds, self.steps = seed, kick, seconds, rounds, steps
        self.name = f"layout-{kick.name}" if kick else "layout-search"
        self.tools, self.start, self.round, self.routed, self.polish, self.deadline = None, None, 0, [], None, None
        self.stats = getattr(kick, "stats", collections.Counter())
        self.trace = []   # per round: what was tried, the search's cost and terms, seconds spent; the run script logs it

    @property
    def note(self):
        return getattr(getattr(self.kick, "m", None), "note", None)

    def describe(self):
        return dict(kick=self.kick.name if self.kick else None, rounds=self.rounds, steps=self.steps, t0=T0, t1=T1, kick_t=KICK_T, weights=clean.WEIGHTS)

    def _next(self, obs):
        """The next new layout to route, or None when the rounds are used up."""
        while self.round <= self.rounds:
            k, began, rng = self.round, time.monotonic(), random.Random(f"{self.seed} {self.round}")
            self.round += 1
            ops = []
            if k == 0 or not self.kick:
                s, lay, t0 = self.start, {}, T0
            else:
                s, t0 = Search(self.tools, self.start.refs, self.start.w), T0 * KICK_T   # the best board, as the harness has it now
                ops, lay = self.kick.propose(s, obs, {})
            lay, cost, steps = s.anneal(lay, rng, self.steps, t0, self.deadline)
            moves = s.moves(lay)
            new = not any(same(moves, m) for m in self.routed)
            self.trace.append(dict(round=k, kick=ops, cost=round(cost, 2), terms=s.terms(lay), steps=steps, new=new, s=round(time.monotonic() - began, 1)))
            if new:
                self.routed.append(moves)
                return moves
        return None

    def act(self, obs):
        if self.deadline is None:
            self.deadline = time.monotonic() + self.seconds - 60   # leave a minute to route the last layout
            self.start = Search(self.tools, self.tools.scope.allowed_refs)
        if obs["results"]:
            return "submit", {}
        if obs["score"] != obs["best"]:
            return "revert", {"reason": "back to the best board"}
        if not self.polish:
            if moves := self._next(obs):
                return "place_layout", {"moves": moves}
            self.polish = Scripted()
        return self.polish.act(obs)
