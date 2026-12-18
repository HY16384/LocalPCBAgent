"""Policies without a model. act(observation) returns (tool name, arguments)."""
import random


class Scripted:
    """Reroute the worst net, one per transaction: with defaults, with vias made expensive, and together with the nets in its way. Open nets get all three first."""
    name = "scripted"

    def __init__(self, seed=0):
        self.tried, self.best = set(), None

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
        if obs["best"] != self.best:   # a better board makes old failures worth retrying, but open nets only if more than the length got better
            unfinished = {r["net"] for r in obs["suspects"] if r["open"]} if self.best and obs["best"][:-1] == self.best[:-1] else set()
            self.best, self.tried = obs["best"], {t for t in self.tried if t[0] in unfinished}
        for unfinished, how in [(True, "plain"), (True, "with blockers")]:
            for row in (r for r in obs["suspects"] if r["open"] == unfinished):
                if (call := self._try(row, how)):
                    return call
        via_rows = sorted(
            (r for r in obs["suspects"] if not r["open"] and r.get("vias", 0) > 0),
            key=lambda r: (
                r.get("pads", 2) > 4,
                r.get("ideal_mm", 999.0) / max(r.get("vias", 1), 1),
                -r.get("vias", 0),
                r["net"],
            ),
        )
        for row in via_rows:
            hows = ("few vias", "with blockers few vias") if row.get("pads", 2) > 4 else ("with blockers few vias", "few vias")
            for how in hows:
                if (call := self._try(row, how)):
                    return call
        for unfinished, how in [(False, "plain"), (False, "with blockers")]:
            for row in (r for r in obs["suspects"] if r["open"] == unfinished):
                if (call := self._try(row, how)):
                    return call
        return "escalate", {"reason": "every suspect net has been tried without improvement"}


def places(parts):
    parts = [p for p in parts if p["connects"]]
    for p in sorted(parts, key=lambda p: -max(c["mm"] for c in p["connects"])):
        yield p["ref"], min(p["connects"], key=lambda c: (c["pins"], -c["mm"]))["nearest"]


class Mover(Scripted):
    """A tougher baseline for placement: put each part, farthest first, next to a pad it connects to, then route like Scripted.
    The pad is on its smallest net: a resistor belongs at the pin it serves, not anywhere on a shared supply.
    The spec's macro_hints go first and choose the pad and side for their parts; a hint that fails leaves its part to the usual rule."""
    name = "mover"

    def __init__(self, seed=0):
        super().__init__(seed)
        self.placed, self.hinted, self.trying = set(), set(), None

    def act(self, obs):
        if not obs["results"]:
            if self.trying and (last := (obs.get("history") or [None])[-1]) and (
                    last["verdict"] in ("no_change", "finish_failed") or not all(e.get("ok") for e in last["edits"])):
                self.placed.discard(self.trying)   # the hint led nowhere: a soft hint, so place the part as if it had none
            self.trying = None
            for h in obs.get("hints") or []:
                if h["ref"] not in self.hinted:
                    self.hinted.add(h["ref"])
                    self.placed.add(h["ref"])
                    self.trying = h["ref"]
                    return "place_near", {"ref": h["ref"], "pad": h["near"], **({"side": h["side"]} if h.get("side") else {})}
            for ref, pad in places(obs["parts"]):
                if ref not in self.placed:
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


POLICIES = {p.name: p for p in (Scripted, Mover, Random)}
