"""Policies without a model. act(observation) returns (tool name, arguments)."""
import collections
import math
import random
import re

from .board import Board

PIECE = re.compile(r"the piece on (\S+) at x (-?[\d.]+) to (-?[\d.]+), y (-?[\d.]+) to (-?[\d.]+) is cut off")
POUR_NETS, POUR_MM = 4, 5   # nets tried per cut-off pour piece, nearest first, and how far from it


def pour_fixes(obs):
    """[((net, how), call)] for open connections of pours. A pin of the block that is cut off from its pour gets the net rejoined: on acoustic-power
    U4's +1V8 output stayed open because only signal nets were tried. For a cut-off pour piece, the nets on its layer are rerouted off it, nearest first:
    a track is likely what closes the piece off. On interface-near the culprit was the nearest of four nets, about 2 mm away."""
    problems = obs.get("problems") or ()
    out = [((n, "rejoin"), ("reroute_net", {"net": n})) for n in obs.get("pours") or () if any(p.startswith(f"open: {n}: ") for p in problems)]
    pieces = [m.groups() for p in problems if (m := PIECE.search(p))]
    if not pieces:
        return out
    b = Board(obs["pcb"])
    for layer, *box in pieces:
        x0, x1, y0, y1 = map(float, box)
        gap = lambda q: math.hypot(max(x0 - q[0], 0, q[0] - x1), max(y0 - q[1], 0, q[1] - y1))
        near = {}
        for c in b.copper:
            if c.net in obs["nets"] and c.layer == layer:
                near[c.net] = min(near.get(c.net, POUR_MM), *map(gap, c.points))
        out += [((n, "off " + layer), ("reroute_net", {"net": n, "avoid_layer": layer})) for n, d in sorted(near.items(), key=lambda kv: kv[1]) if d < POUR_MM][:POUR_NETS]
    return out


class Scripted:
    """Reroute one net per transaction: open nets first, then the connected net with the most excess (length and vias, as the score counts them) with defaults,
    then every net with vias made expensive or together with the nets in its way, then the rest with defaults. That one plain reroute comes early because
    place_layout charges 20 mm a via and the score 7.5, so it leaves long detours: +1V2 on acoustic-power lost 24 points in one go. Tried from five saved
    boards against vias first: better on four (by 1 to 87), 10 worse on camera."""
    name = "scripted"

    def __init__(self, seed=0):
        self.tried, self.best, self.again = set(), None, False

    def _try(self, row, how):
        if (row["net"], how) in self.tried:
            return None
        if how in ("few vias", "with blockers few vias") and row.get("vias", 0) == 0:
            return None
        if how in ("with blockers", "with blockers few vias") and not row["blocking_nets"]:
            return None
        self.tried.add((row["net"], how))
        if how == "with blockers few vias":
            return "reroute_nets", {"nets": [row["net"], *row["blocking_nets"][:2]], "via_cost": 30}
        if how == "with blockers":
            return "reroute_nets", {"nets": [row["net"], *row["blocking_nets"][:2]]}
        if how == "few vias":
            return "reroute_net", {"net": row["net"], "via_cost": 30}
        return "reroute_net", {"net": row["net"]}

    def act(self, obs):
        if obs["results"]:
            return "submit", {}
        if obs["best"] != self.best:   # a better board makes old failures worth retrying: at once if more than the length got better, else after everything new
            self.again = bool(self.best and obs["best"][:-1] == self.best[:-1])
            self.best, self.tried = obs["best"], self.tried if self.again else set()
        for key, call in pour_fixes(obs):   # pours first: they count as open
            if key not in self.tried:
                self.tried.add(key)
                return call
        unfinished, done = ([r for r in obs["suspects"] if r["open"] == o] for o in (True, False))
        via_rows = sorted(
            (r for r in done if r.get("vias", 0) > 0),
            key=lambda r: (
                r.get("pads", 2) > 4,
                r.get("ideal_mm", 999.0) / max(r.get("vias", 1), 1),
                -r.get("vias", 0),
                r["net"],
            ),
        )
        todo = [(r, how) for how in ("plain", "with blockers") for r in unfinished]
        todo += [(r, "plain") for r in sorted(done, key=lambda r: -r.get("excess_mm", 0))[:1]]
        todo += [(r, how) for r in via_rows for how in (("few vias", "with blockers few vias") if r.get("pads", 2) > 4 else ("with blockers few vias", "few vias"))]
        todo += [(r, how) for how in ("plain", "with blockers") for r in done]
        for row, how in todo:
            if (call := self._try(row, how)):
                return call
        if self.again:   # the board got shorter since these failed; open nets and pours need more than that
            still = {r["net"] for r in unfinished}
            self.again, self.tried = False, {t for t in self.tried if t[0] in still or t[1] == "rejoin"}
            return self.act(obs)
        return "escalate", {"reason": "every suspect net has been tried without improvement"}


def places(parts):
    parts = [p for p in parts if p["connects"]]
    for p in sorted(parts, key=lambda p: -max(c["mm"] for c in p["connects"])):
        yield p["ref"], min(p["connects"], key=lambda c: (c["pins"], -c["mm"]))["nearest"]


class Mover(Scripted):
    """A tougher baseline for placement: put each part, farthest first, next to a pad it connects to, then route like Scripted.
    The pad is on its smallest net: a resistor belongs at the pin it serves, not anywhere on a shared supply.
    Parts go in batches of up to BATCH with place_group, so shared rails are routed once per batch, not once per part;
    a batch that fails or adds DRC errors is placed again one part at a time.
    The spec's macro_hints go first, one at a time, and choose the pad and side for their parts; a hint that fails leaves its part to the usual rule."""
    name = "mover"
    BATCH = 4   # 6 (place_group's limit) lifted half of charger-near's buck at once and tangled it

    def __init__(self, seed=0):
        super().__init__(seed)
        self.placed, self.hinted, self.single, self.trying = set(), set(), set(), set()

    def act(self, obs):
        if not obs["results"]:
            last = (obs.get("history") or [None])[-1]
            if self.trying and last and (_failed(last) or last["verdict"] == "reverted_to_best" or obs["score"][0] > obs["best"][0]
                                         or len(self.trying) > 1 and obs["score"][1] > obs["best"][1]):   # a batch that left more open connections too
                self.placed -= self.trying   # its last try led nowhere (a Manager's revert included): place each part on its own
                self.single |= self.trying
            self.trying = set()
            for h in obs.get("hints") or []:
                if h["ref"] not in self.hinted:
                    self.hinted.add(h["ref"])
                    self.placed.add(h["ref"])
                    self.trying = {h["ref"]}
                    return "place_near", {"ref": h["ref"], "pad": h["near"], **({"side": h["side"]} if h.get("side") else {})}
            todo = [(r, p) for r, p in places(obs["parts"]) if r not in self.placed]
            batch = []
            for r, p in todo:   # place_group wants each target pad on a part that doesn't move in the same group
                if r not in self.single and len(batch) < self.BATCH and p.rsplit(".", 1)[0] not in {x for x, _ in batch} \
                        and r not in {q.rsplit(".", 1)[0] for _, q in batch}:
                    batch.append((r, p))
            if len(batch) > 1:
                self.trying = {r for r, _ in batch}
                self.placed |= self.trying
                return "place_group", {"moves": [{"ref": r, "pad": p} for r, p in batch]}
            if todo:
                ref, pad = todo[0]
                self.placed.add(ref)
                return "place_near", {"ref": ref, "pad": pad}
        return super().act(obs)


class Random:
    """Baseline B: random legal-looking edits, so any advantage of a model must come from its choices."""
    name = "random"

    def __init__(self, seed=0):
        self.rng, self.planned = random.Random(seed), 0

    def act(self, obs):
        r = self.rng
        if not obs["results"]:
            self.planned = r.randint(1, 3)
        if len(obs["results"]) >= self.planned:
            return "submit", {}
        if len(obs["movable"]) > 1 and r.random() < 0.05:
            moves = [{"ref": p["ref"], "pad": r.choice(p["connects"])["nearest"]} for p in r.sample(obs["parts"], min(len(obs["parts"]), r.randint(2, 3))) if p["connects"]]
            if len(moves) > 1:
                return "place_group", {"moves": moves}
        if obs["movable"] and r.random() < 0.3:
            ref = r.choice(obs["movable"])
            links = [c for p in obs["parts"] if p["ref"] == ref for c in p["connects"]]
            if links and r.random() < 0.5:
                return "place_near", {"ref": ref, "pad": r.choice(links)["nearest"]}
            if r.random() < 0.25:
                return "rotate_component", {"ref": ref, "angle": r.choice([90, 180, 270])}
            return "move_component", {"ref": ref, "dx": r.choice([-1, -.5, -.25, 0, .25, .5, 1]), "dy": r.choice([-1, -.5, -.25, .25, .5, 1])}
        if len(obs["nets"]) > 2 and r.random() < 0.3:
            return "reroute_nets", {"nets": r.sample(obs["nets"], r.randint(2, 3))}
        return "reroute_net", {"net": r.choice(obs["nets"]), "via_cost": r.choice([1, 3, 7.5, 15, 30])}


class RandomEscape:
    """The control for escape sources: 2-3 movable parts, each next to a random pad it connects to on a part that stays, on a random side."""
    name = "random"

    def __init__(self, seed=0):
        self.rng = random.Random(seed)

    def propose(self, obs):
        r = self.rng
        parts = [p for p in obs["parts"] if p["connects"] and p["ref"] in obs["movable"]]
        for _ in range(10 if len(parts) > 1 else 0):   # one unlucky draw (parts that only reach each other) must not end the run
            group = r.sample(parts, min(len(parts), r.randint(2, 3)))
            refs, moves = {p["ref"] for p in group}, []
            for p in group:
                if pads := [c["nearest"] for c in p["connects"] if c["nearest"].rsplit(".", 1)[0] not in refs]:
                    moves.append({"ref": p["ref"], "pad": r.choice(pads), **({"side": s} if (s := r.choice("NSEW-")) != "-" else {})})
            if len(moves) > 1:
                return {"moves": moves}
        return None


def _failed(last):
    """The last transaction changed nothing that stayed: refused, no change or unfinished."""
    return last["verdict"] in ("no_change", "finish_failed") or not all(e.get("ok") for e in last["edits"])


class Manager:
    """Milestone 3's plain-Python Manager. Fast pass: Mover, then Scripted, until Scripted runs out of ideas or STALL transactions bring nothing.
    Then, until the board is good enough, up to `escapes` structural escapes: one place_group from the escape source,
    `polish` Scripted transactions on top, and back to the best board unless the window ends on it."""
    STALL = 4         # transactions without significant progress that end the fast pass
    DRIFT = 3         # fast-pass transactions without a new best after which the Manager goes back to the best board, as the loop does by default
    MIN_GAIN = 1.0    # minimum routing-cost drop (mm) that resets STALL once higher tiers match
    EXCESS = 1.25     # good enough: routing cost of the worst nets at most this many times their ideal length
    limits = dict(max_non_improving=10 ** 6, stall_limit=10 ** 6, transactions=10 ** 6)   # the Manager decides when to go back and stop; time limits the run

    def __init__(self, seed=0, escape=None, escapes=3, polish=3):
        self.escape, self.escapes, self.polish = escape or RandomEscape(seed), escapes, polish
        self.name = f"manager-{self.escape.name}"
        self.fast, self.phase, self.streak, self.drift, self.mark, self.window = Mover(seed), "fast", 0, 0, None, None
        self.refusals = collections.Counter()   # why edits were refused, over the whole run: an escape source sees it
        if hasattr(self.escape, "stats"):   # a model's tokens and replies go into the loop's log
            self.stats = self.escape.stats

    @property
    def note(self):
        return getattr(self.escape, "note", None)

    def describe(self):
        return dict(escape=self.escape.name, escapes=self.escapes, polish=self.polish, **(self.escape.describe() if hasattr(self.escape, "describe") else {}))

    @staticmethod
    def good_enough(obs):
        """On the best board: no errors added, nothing open, no rule broken (errors the board started with don't count), routes near their ideal."""
        added, open_, _, rules, _ = obs["best"]
        rows = [r for r in obs["suspects"] if not r["open"]]
        cost, ideal = sum(r["length_mm"] + 7.5 * r["vias"] for r in rows), sum(r["ideal_mm"] for r in rows)
        return not (added or open_ or rules) and (not ideal or cost <= Manager.EXCESS * ideal)

    def act(self, obs):
        if obs["results"]:
            return "submit", {}   # one edit per transaction, as Scripted and Mover
        last = (obs.get("history") or [None])[-1]
        new_refusal = False
        for e in (last or {}).get("edits", []):
            if not e.get("ok") and (why := e.get("reason", "")) and not why.startswith("already tried"):
                new_refusal |= not self.refusals[why[:160]]
                self.refusals[why[:160]] += 1
        if self.phase == "fast":
            if self.mark is None:
                self.mark = obs["best"]
            if not last:
                self.streak = self.drift = 0
            elif last["verdict"] == "best":
                self.drift = 0
                if obs["best"][:-1] < self.mark[:-1] or self.mark[-1] - obs["best"][-1] >= self.MIN_GAIN:
                    self.streak = 0
                    self.mark = obs["best"]
                else:
                    self.streak += 1
            elif last["verdict"] != "reverted_to_best":
                # a refusal seen before (an unroutable pair tried again) says nothing new, so it doesn't use up the polish
                self.streak += not (last["verdict"] == "no_change" and not new_refusal and any(not e.get("ok") for e in last["edits"]))
                self.drift += last["verdict"] == "kept"   # only a kept board drifts; a refused edit leaves the board as it was
            if obs["score"] != obs["best"] and (obs["score"][0] > obs["best"][0] or self.drift >= self.DRIFT):
                self.drift = 0   # never build on a board with new DRC errors: it can't beat the best, so every later move would be lost
                return "revert", {"reason": "the last edit added DRC errors" if obs["score"][0] > obs["best"][0] else f"{self.DRIFT} transactions without a better board"}
            name, args = self.fast.act(obs)
            if name in ("place_near", "place_group"):
                self.streak = 0   # still placing: no stall yet
                self.mark = obs["best"]
            if name != "escalate" and self.streak < self.STALL:
                return name, args
            self.phase = "escape"
        if self.window:   # inside an escape: polish, then judge the window
            base, polisher, left = self.window
            self.window = None
            if not (left == self.polish and _failed(last)) and left:   # a refused escape gets no polish
                self.window = (base, polisher, left - 1)
                name, args = polisher.act(obs)
                if name != "escalate":
                    return name, args
                self.window = None
        if obs["score"] != obs["best"]:
            return "revert", {"reason": "back to the best board"}
        if self.good_enough(obs):
            return "escalate", {"reason": "done: no errors added, nothing open, no rule broken, and routes near their ideal length"}
        if self.escapes <= 0:
            return "escalate", {"reason": "escapes used up"}
        if not (plan := self.escape.propose({**obs, "refusals": dict(self.refusals)})):
            return "escalate", {"reason": f"the {self.escape.name} escape source has nothing to propose"}
        if "escalate" in plan:   # the packet for the engineer: the source's diagnosis; the log has the score and the board
            return "escalate", {"reason": f"the {self.escape.name} escape source escalates: {plan['escalate']}"}
        self.escapes -= 1
        self.window = (obs["best"], Scripted(), self.polish)
        return "place_group", plan


POLICIES = {p.name: p for p in (Scripted, Mover, Random)}
POLICIES["manager-random"] = Manager
