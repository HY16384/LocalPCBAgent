"""Transaction loop: judge groups of edits by the Board Score and always keep the best board.

    python -m pcb_agent.loop PROJECT_FOLDER RUN_FOLDER --policy scripted --transactions 5
"""
import argparse
import dataclasses
import json
import time
from pathlib import Path

from . import krt, policies
from .board import Board
from .evaluate import drc, errors, problems, score, triage
from .project import Snapshots, copy_project, fingerprint
from .spec import Spec
from .tools import Rejected, Tools


@dataclasses.dataclass
class Limits:
    max_edits: int = 6
    max_non_improving: int = 3
    stall_limit: int = 10
    transactions: int = 20
    seconds: float = 3600


class Harness:
    def __init__(self, src, run, limits=None, spec=None):
        self.run_dir, self.limits = Path(run), limits or Limits()
        if self.run_dir.exists() and any(self.run_dir.iterdir()):
            raise FileExistsError(f"{run} is not empty")
        copy_project(src, self.run_dir / "work")
        self.snaps = Snapshots(self.run_dir / "work", self.run_dir / "snapshots")
        self.tools = Tools(self.run_dir / "work", spec)
        self.rules = fingerprint(self.run_dir / "work", boards=False)
        self.rejections, self.results = [], []

    def log(self, **record):
        with open(self.run_dir / "log.jsonl", "a") as f:
            f.write(json.dumps(record) + "\n")

    def evaluate(self):
        d = self.tools.known = self.tools._drc(self.tools)
        return score(self.tools.board, d, self.tools.spec)

    def broken(self):
        return [text for _, text in self.tools.spec.violations(self.tools.board)]

    def observe(self):
        """What a policy sees. A model will get this as text."""
        b, scope = self.tools.board, self.tools.scope
        nets = [n for n in b.pads if scope.can_route(n) and n not in b.zone_nets and len(b.pads[n]) > 1]
        # Nets that break a hard constraint come first: that tier outweighs routing cost.
        suspects = sorted(triage(b, set(nets)), key=lambda r: not self.tools.spec.violations(b, r["net"]))
        return dict(score=self.current_score, best=self.best_score, problems=problems(self.tools.known), constraint_violations=self.broken(), suspects=suspects[:10], nets=sorted(nets),
                    movable=sorted(r for r in b.poses if scope.can_move(r)), rejections=self.rejections[-5:],
                    edits_left=self.limits.max_edits - self.edits, results=self.results)

    def restore(self, snap):
        self.snaps.restore(snap)
        self.tools.reload()

    def run(self, policy):
        start, lim = time.monotonic(), self.limits
        self.edits = 0
        self.current_score = self.best_score = self.start_score = self.evaluate()
        self.best = self.current = self.snaps.save()
        best_drc = self.tools.known
        self.log(type="start", policy=policy.name, krt_commit=krt.commit(), score=self.start_score, snapshot=self.best,
                 errors=dict(errors(self.tools.known)), limits=dataclasses.asdict(lim), spec=dataclasses.asdict(self.tools.spec),
                 constraint_violations=self.broken(), no_width_decision=self.tools.spec.undecided(self.tools.board, self.tools.classes),
                 no_pair_decision=self.tools.spec.undecided_pairs(self.tools.board))
        non_improving = stall = done = 0
        stop = None
        while not stop:
            if done >= lim.transactions:
                stop = "transactions"
            elif stall >= lim.stall_limit:
                stop = "stalled"
            elif time.monotonic() - start > lim.seconds:
                stop = "time"
            if stop:
                break
            done += 1
            began, known, found = time.monotonic(), self.tools.known, None
            how, changed, spent = self.transact(policy, done, start)
            broken = self.broken()
            if how == "submit" and changed:
                self.tools.ms.clear()
                new, found = self.evaluate(), problems(self.tools.known)
                spent += self.tools.ms
                if new < self.best_score:
                    verdict, non_improving, stall = "best", 0, 0
                    self.current = self.best = self.snaps.save()
                    self.current_score = self.best_score = new
                    best_drc = self.tools.known
                else:
                    verdict, non_improving, stall = "kept", non_improving + 1, stall + 1
                    self.current, self.current_score = self.snaps.save(), new
                    if non_improving >= lim.max_non_improving:
                        verdict, non_improving = "reverted_to_best", 0
                        self.restore(self.best)
                        self.current, self.current_score, self.tools.known = self.best, self.best_score, best_drc
            else:
                verdict, new, stall = "no_change" if how == "submit" else how, None, stall + 1
                self.restore(self.current)
                self.tools.known = known
                if how in ("escalate", "time"):
                    stop = how
            self.log(type="transaction", n=done, verdict=verdict, score=new, problems=found, constraint_violations=broken, best=self.best_score, snapshot=self.current,
                     edits=self.edits, total_ms=round((time.monotonic() - began) * 1000), elapsed_s=round(time.monotonic() - start, 1), **spent)
        return self.finish(stop, done, start)

    def transact(self, policy, n, start):
        self.edits, self.results, changed = 0, [], False
        spent = type(self.tools.ms)()
        while self.edits < self.limits.max_edits:
            if time.monotonic() - start > self.limits.seconds:
                return "time", changed, spent
            t = time.monotonic()
            name, args = policy.act(self.observe())
            model_ms = round((time.monotonic() - t) * 1000)
            spent["model_ms"] += model_ms
            if name in ("submit", "abandon", "escalate"):
                self.log(type="control", transaction=n, tool=name, args=args, model_ms=model_ms)
                return name, changed, spent
            self.edits += 1
            self.tools.ms.clear()
            t = time.monotonic()
            try:
                result = {"ok": True, **self.tools.call(name, args)}
                changed |= result["changed"]
            except Rejected as e:
                result = {"ok": False, "reason": str(e)}
                self.rejections.append(dict(tool=name, args=args, reason=str(e)))
            if fingerprint(self.tools.work, boards=False) != self.rules:
                raise RuntimeError("project rules or schematics changed; stopping the run")
            self.results.append(dict(tool=name, args=args, **result))
            spent += self.tools.ms
            self.log(type="edit", transaction=n, tool=name, args=args, result=result, model_ms=model_ms,
                     total_ms=round((time.monotonic() - t) * 1000), **self.tools.ms)
        return "submit", changed, spent

    def finish(self, stop, done, start):
        """Export the best board with its zones refilled, then check that it still scores the same."""
        self.restore(self.best)
        out = copy_project(self.run_dir / "work", self.run_dir / "best")
        drc(out, save=True)
        final = score(Board(out), drc(out), self.tools.spec)
        if final != self.best_score:
            raise RuntimeError(f"exported board scores {final}, expected {self.best_score}")
        result = dict(stop=stop, transactions=done, start=self.start_score, best=self.best_score,
                      seconds=round(time.monotonic() - start, 1), board=str(out))
        self.log(type="finish", **result)
        return result


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("project")
    p.add_argument("run")
    p.add_argument("--policy", choices=policies.POLICIES, default="scripted")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--spec", help="Hybrid Layout Spec (JSON): edit scope, minimum track widths and differential pairs")
    for f in dataclasses.fields(Limits):
        p.add_argument("--" + f.name.replace("_", "-"), type=f.type, default=f.default)
    a = p.parse_args()
    limits = Limits(**{f.name: getattr(a, f.name) for f in dataclasses.fields(Limits)})
    print(json.dumps(Harness(a.project, a.run, limits, Spec.load(a.spec) if a.spec else None).run(policies.POLICIES[a.policy](a.seed)), indent=1))


if __name__ == "__main__":
    main()
