"""Adjust a placement someone else drew (Phase 3): shift a chip with its parts, or the whole block, as one piece; then let each part move a little,
on a leash; then clean up the routing. The layout stays the drawer's: no swaps, no jumps, and turning only where something is wrong."""
import itertools
import math
import random
import re
import time

from .board import RAIL_PADS
from .policies import PIECE
from .search import KICK_T, POLISH_S, STEPS, T0, Layout, Search, same

SHIFT_MM, BLOCK_MM, SHIFTS = 5, 10, 3   # how far a chip with its parts and the whole block may shift, in steps of 1 mm, and how many shifts are routed
SETTLE_MM, SHIFT_TRIES = 8, 200   # how far a part may go to get off something the shift puts it on (as Search.settle), and how many shifts are tried
SPOTS = sorted((k for k in itertools.product([i / 2 for i in range(-2 * SETTLE_MM, 2 * SETTLE_MM + 1)], repeat=2) if math.hypot(*k) <= SETTLE_MM), key=lambda k: math.hypot(*k))
LEASH_MM = 1.5, 3   # each way along x and y, on a board that is finished and on one that is not
CAP_MM = 3   # a capacitor stays this near its pin, or as near as it was drawn. Designers' dense boards: 1.1 to 2.9
NEAR_MM = 3   # parts this near an open connection or a new error may turn too: often a neighbour blocks the pad
STALL = 3   # routed layouts without a better board before a finished one goes on to the rerouting
AT = re.compile(r"at \((-?[\d.]+), (-?[\d.]+)\)")


class Leashed(Search):
    def __init__(self, t, refs, home=None, leash=math.inf, turning=(), caps=None):
        """home: {part: (x, y)} the leash is tied to. caps: {capacitor: the farthest it may be from its pin}; worked out from this board if not given."""
        super().__init__(t, refs)
        self.tied, self.leash, self.turning = home or {}, leash + 1e-6, set(turning)
        self.caps = caps or {r: max(CAP_MM, self.stray({}, r)) + 1e-6 for r, pairs in self.serves.items() if pairs}

    def stray(self, lay, r):
        """How far a capacitor is from the pin it serves, as clean._stray measures it."""
        own = self._put(r, lay.get(r))[0]
        there = lambda q: self._put(q[0], lay.get(q[0]))[0][q[1]] if type(q) is tuple else q
        return min(math.dist(own[i][3:5], there(q)[3:5]) for i, q in self.serves[r])

    def near_pins(self, lay):
        return all(self.stray(lay, r) <= mm for r, mm in self.caps.items())

    def legal(self, lay, refs, roomy=True):
        for r in refs:
            if r in self.tied and max(abs(a - b) for a, b in zip(self.centre(lay, r)[0], self.tied[r])) > self.leash:
                return False
        return self.near_pins(lay) and super().legal(lay, refs, roomy)

    def _step(self, lay, rng):
        lay, r = dict(lay), rng.choice(self.refs)
        at, turn = self.centre(lay, r)
        if r in self.turning and rng.random() < .3:
            self._set(lay, r, at, turn + rng.choice((90, 180, 270)))
        else:
            self._set(lay, r, (at[0] + rng.gauss(0, 1), at[1] + rng.gauss(0, 1)), turn)
        return lay, [r]

    def _unstick(self, lay):
        """The shifted group with each part that hits something moved to the nearest free spot, larger parts first.
        None if one finds none, or if more than half of them leave the group: that would be a new layout, not a shift."""
        lay, done, left = dict(lay), [], len(lay) // 2
        if sum(not self._free(r, at, False) for r, at in lay.items()) > left:
            return None
        for r in sorted(lay, key=lambda r: -self.size[r]):
            others = [o for o in self.refs if o not in lay] + done   # parts still to come may yet move away
            x, y, turn = lay[r]
            for u, v in SPOTS:
                at = (x + u, y + v, turn)
                if self._free(r, at, False) and all(self._apart(r, at, o, lay.get(o), False) for o in others) and self._pins_ok({**lay, r: at}, r, done):
                    lay[r] = at
                    done.append(r)
                    left -= bool(u or v)
                    break
            else:
                return None
            if left < 0:
                return None
        return lay if self.near_pins(lay) else None

    def _pins_ok(self, lay, r, done):
        return r not in self.caps or self.stray(lay, r) <= self.caps[r] or not any(type(q) is tuple and q[0] in done for _, q in self.serves[r])

    def shifts(self):
        """The SHIFTS most promising shifts, as layouts. A part that lands on something that stays goes to the nearest free spot within SETTLE_MM:
        on pic-boost every large shift of the whole block puts C5 on a capacitor that stays, and often one or two others on something."""
        found, base = [], self.cost({})
        groups = {frozenset([ic, *small]): SHIFT_MM for ic, small in self.cluster.items()}
        for group, far in {**groups, frozenset(self.refs): BLOCK_MM}.items():
            for dx, dy in itertools.product(range(-far, far + 1), repeat=2):
                lay = {r: (dx, dy, 0) for r in self.refs if r in group}
                if (dx or dy) and self.near_pins(lay) and (c := self.cost(lay)) < base:
                    found.append((c, dx, dy, sorted(group), lay))
        out = []
        for _, dx, dy, group, lay in sorted(found, key=lambda f: f[:4])[:SHIFT_TRIES]:
            if any(group == g and math.dist((dx, dy), at) < 2 for g, at, _ in out):
                continue
            if (lay := self._unstick(lay)) and self.cost(lay) < base:
                out.append((group, (dx, dy), lay))
            if len(out) == SHIFTS:
                break
        return [lay for *_, lay in out]


def troubled(problems, b, refs, blockers):
    """The movable parts that may turn: on, in the way of, or near an open connection or a new error, from the lines of evaluate.problems."""
    out, pads = set(), [p for ps in [*b.pads.values(), b.loose] for p in ps if p.ref in refs]
    for text in problems:
        boxes = [(float(x), float(y)) * 2 for x, y in AT.findall(text)]
        if piece := PIECE.search(text):
            x0, x1, y0, y1 = map(float, piece.groups()[1:])
            boxes.append((x0, y0, x1, y1))
        for x0, y0, x1, y1 in boxes:
            out |= {p.ref for p in pads if math.hypot(max(x0 - p.x, 0, p.x - x1), max(y0 - p.y, 0, p.y - y1)) <= NEAR_MM}
        net = text.removeprefix("open: ").partition(": ")[0]
        if text.startswith("open: ") and net in b.pads and len(b.pads[net]) <= RAIL_PADS:   # a rail's straight lines cross the whole board
            out |= {w[4:].rpartition(".")[0] for w in blockers(net) if w.startswith("pad ")} & set(refs)
    return out


class Wiggle(Layout):
    """Every better board is the base of the next step, however small the gain. Whether the new placement is worth having is for the caller to say,
    against the same draft with only its routing cleaned up: judged step by step, a good shift was refused for one via that the cleanup takes out."""
    def __init__(self, seed=0, seconds=900, steps=STEPS):
        super().__init__(seed, seconds=seconds, steps=steps)
        self.name, self.queue, self.home, self.leash, self.caps, self.fails = "wiggle", None, None, None, None, 0

    def describe(self):
        return dict(leash=LEASH_MM, shift=(SHIFT_MM, BLOCK_MM, SHIFTS), cap_mm=CAP_MM, steps=self.steps)

    def _next(self, obs):
        t, refs, end = self.tools, self.start.refs, self.began + self.seconds - POLISH_S
        if self.queue is None:
            s = Leashed(t, refs)
            self.caps, self.routed = s.caps, [s.moves({})]
            self.queue = [s.moves(lay) for lay in s.shifts()]
            self.trace.append(dict(shifts=self.queue, caps=self.caps))
        if self.queue:
            self.routed.append(self.queue.pop(0))
            return self.routed[-1]
        finished = not any(obs["best"][:2])
        if self.home is None:
            self.home, self.leash = {r: t.board.poses[r][:2] for r in refs}, LEASH_MM[not finished]
        self.fails = self.fails + 1 if obs["best"] == self.seen else 0
        self.seen = obs["best"]
        while time.monotonic() < end and not (finished and self.fails >= STALL):
            rng, turning = random.Random(f"{self.seed} {self.round}"), set() if finished else troubled(obs["problems"], t.board, refs, t.blockers)
            self.round += 1
            s = Leashed(t, refs, self.home, self.leash, turning, self.caps)
            lay, cost, steps = s.anneal({}, rng, self.steps, T0 * KICK_T, end)
            moves = s.moves(lay)
            new = not any(same(moves, m) for m in self.routed)
            self.trace.append(dict(round=self.round, cost=round(cost, 2), start=round(s.cost({}), 2), steps=steps, new=new, turning=sorted(turning)))
            if new:
                self.routed.append(moves)
                return moves
            self.fails += 1
        return None
