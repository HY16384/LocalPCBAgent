"""Policies without a model. act(observation) returns (tool name, arguments)."""
import random


class Scripted:
    """Reroute the worst net, one per transaction: first with defaults, then with vias made expensive."""
    name = "scripted"

    def __init__(self, seed=0):
        self.tried, self.best = set(), None

    def act(self, obs):
        if obs["results"]:
            return "submit", {}
        if obs["best"] != self.best:   # a better board makes old failures worth retrying
            self.best, self.tried = obs["best"], set()
        for options in ({}, {"via_cost": 30}):
            for row in obs["suspects"]:
                key = (row["net"], bool(options))
                if key not in self.tried:
                    self.tried.add(key)
                    return "reroute_net", {"net": row["net"], **options}
        return "escalate", {"reason": "every suspect net has been tried without improvement"}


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
        if obs["movable"] and r.random() < 0.3:
            ref = r.choice(obs["movable"])
            if r.random() < 0.25:
                return "rotate_component", {"ref": ref, "angle": r.choice([90, 180, 270])}
            return "move_component", {"ref": ref, "dx": r.choice([-1, -.5, -.25, 0, .25, .5, 1]), "dy": r.choice([-1, -.5, -.25, .25, .5, 1])}
        return "reroute_net", {"net": r.choice(obs["nets"]), "via_cost": r.choice([1, 3, 7.5, 15, 30])}


POLICIES = {p.name: p for p in (Scripted, Random)}
