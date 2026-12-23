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
from .evaluate import cut_off, drc, errors, open_nets, problems, score, split_pour, triage
from .model import GemmaEscape, Model
from .project import Snapshots, copy_project, fingerprint
from .spec import Spec
from .tools import RAIL_PADS, Rejected, Tools


@dataclasses.dataclass
class Limits:
    max_edits: int = 6
    max_non_improving: int = 3
    stall_limit: int = 10
    transactions: int = 20
    seconds: float = 3600


class Harness:
    def __init__(self, src, run, limits=None, spec=None, start_drc=None, newest=False):
        """`start_drc`: the DRC of the board errors are counted from, when that is not `src` but an earlier one.
        `newest`: the result is the latest board with no more faults of any kind, whatever it costs, and a revert takes back the last such edit. For touching up a board whose length is not the point."""
        self.run_dir, self.limits, self.edits = Path(run), limits or Limits(), 0
        if self.run_dir.exists() and any(self.run_dir.iterdir()):
            raise FileExistsError(f"{run} is not empty")
        copy_project(src, self.run_dir / "work")
        self.snaps = Snapshots(self.run_dir / "work", self.run_dir / "snapshots")
        self.tools = Tools(self.run_dir / "work", spec)
        self.rules = fingerprint(self.run_dir / "work", boards=False)
        self.results, self.history, self.useless, self.start_drc = [], [], {}, start_drc
        self.newest = newest

    def log(self, **record):
        with open(self.run_dir / "log.jsonl", "a") as f:
            f.write(json.dumps(record) + "\n")

    def evaluate(self):
        d = self.tools.known = self.tools._drc(self.tools)
        if split_pour(d):
            d["cut_off"] = cut_off(self.tools.pcb)
        return score(self.tools.board, d, self.tools.spec, self.start_drc)

    def broken(self):
        return [text for _, text in self.tools.spec.violations(self.tools.board)]

    def observe(self):
        """What a policy sees. A model gets this as text."""
        b, scope = self.tools.board, self.tools.scope
        nets = [n for n in b.pads if scope.can_route(n) and n not in b.zone_nets and len(b.pads[n]) > 1]
        # Open nets come first, then nets that break a hard constraint: those tiers outweigh routing cost.
        unfinished = open_nets(self.tools.known)
        suspects = sorted(({**r, "open": r["net"] in unfinished} for r in triage(b, set(nets))),
                          key=lambda r: (not r["open"], not self.tools.spec.violations(b, r["net"])))
        for row in suspects[:10]:
            row["in_the_way"] = self.tools.blockers(row["net"])
            names = dict.fromkeys(w.split(" of ", 1)[1] for w in row["in_the_way"] if " of " in w)
            row["blocking_nets"] = [n for n in names if n in nets]
            row["in_the_way"] = [w + " (locked)" * (" of " in w and w.split(" of ", 1)[1] not in nets) for w in row["in_the_way"]]
            row["blocking_parts"] = self.tools.corridor_parts(row["net"])
        # One suspect is described in full and drawn: the worst one not routed in the last transaction. So an open net comes back every other time.
        recent = {n for h in self.history[-1:] for r in h["edits"] for n in [r["args"].get("net"), *(r["args"].get("nets") or [])] if isinstance(n, str)}
        focus = [self.tools.describe_net(s["net"]) for s in sorted(suspects[:10], key=lambda s: s["net"] in recent)[:1]]
        return dict(pcb=str(self.tools.pcb), goal=self.tools.spec.goal, bbox=scope.place_bbox or scope.allowed_bbox, history=self.history[-10:],
                    focus=focus, layers=self.tools.layers(), score=self.current_score, best=self.best_score,
                    pours=sorted(n for n in b.zone_nets if any(scope.can_move(p.ref) for p in b.pads[n])),
                    problems=problems(self.tools.known, self.start_drc, scope=scope), constraint_violations=self.broken(), suspects=suspects[:10],
                    crossings=self.tools.crossings(), parts=self.tools.describe_parts(), nets=sorted(nets),
                    movable=sorted(r for r in b.poses if scope.can_move(r)), hints=self.tools.spec.macro_hints,
                    edits_left=self.limits.max_edits - self.edits, results=self.results)

    def restore(self, snap):
        self.snaps.restore(snap)
        self.tools.reload()

    def run(self, policy):
        start, lim = time.monotonic(), self.limits
        self.current_score = self.best_score = self.start_score = self.evaluate()
        self.best = self.current = self.snaps.save()
        best_drc = self.tools.known
        kept = [(self.best, self.best_score, best_drc)]
        self.start_drc = self.start_drc or best_drc
        self.log(type="start", policy=policy.name, **(policy.describe() if hasattr(policy, "describe") else {}), krt_commit=krt.commit(), score=self.start_score, snapshot=self.best,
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
            if how == "submit" and changed and not self.finish_moves(done, spent):
                how = "finish_failed"   # a board with parts left unrouted is no base to build on: undo the transaction
            broken = self.broken()
            if how in ("submit", "time") and changed:   # work in progress when time runs out still counts
                self.tools.ms.clear()
                new, found = self.evaluate(), problems(self.tools.known, self.start_drc, scope=self.tools.spec.scope)
                spent += self.tools.ms
                if all(a <= b for a, b in zip(new[:4], self.best_score[:4])) if self.newest else new < self.best_score:
                    verdict, non_improving, stall = "best", 0, 0
                    self.current = self.best = self.snaps.save()
                    self.current_score = self.best_score = new
                    best_drc = self.tools.known
                    kept.append((self.best, new, best_drc))
                else:
                    verdict, non_improving, stall = "kept", non_improving + 1, stall + 1
                    self.current, self.current_score = self.snaps.save(), new
                    if non_improving >= lim.max_non_improving:
                        verdict, non_improving = "reverted_to_best", 0
                        self.restore(self.best)
                        self.current, self.current_score, self.tools.known = self.best, self.best_score, best_drc
            elif how == "revert":   # the policy asks for the best board back
                if self.newest and self.current == self.best and len(kept) > 1:
                    kept.pop()
                    self.best, self.best_score, best_drc = kept[-1]
                verdict, new = "reverted_to_best", None
                self.restore(self.best)
                self.current, self.current_score, self.tools.known = self.best, self.best_score, best_drc
            else:
                verdict, new, stall = "no_change" if how == "submit" else how, None, stall + 1
                self.restore(self.current)
                self.tools.known = known
                if how == "escalate":
                    stop = how
            if how == "time":
                stop = how
            self.history.append(dict(edits=self.results, verdict=verdict, score=new))
            if self.last_ok and verdict in ("kept", "reverted_to_best", "no_change", "finish_failed"):
                # The last edit that went through, keyed by the board it ran on: after the same earlier edits that board is the same again,
                # so a repeated chain of route=false moves is refused at its last step.
                self.useless.setdefault(self.last_ok, f"the result was {verdict}, score {new}")
            self.log(type="transaction", n=done, verdict=verdict, score=new, problems=found, constraint_violations=broken, best=self.best_score, snapshot=self.current,
                     edits=self.edits, total_ms=round((time.monotonic() - began) * 1000), elapsed_s=round(time.monotonic() - start, 1), **spent)
        return self.finish(stop, done, start)

    def transact(self, policy, n, start):
        self.edits, self.results, changed, self.last_ok = 0, [], False, None
        spent = type(self.tools.ms)()
        while self.edits < self.limits.max_edits:
            if time.monotonic() - start > self.limits.seconds:
                return "time", changed, spent
            t = time.monotonic()
            name, args = policy.act(self.observe())
            model_ms = round((time.monotonic() - t) * 1000)
            extra = dict(getattr(policy, "stats", {}))   # tokens, invalid replies, render time
            if extra:
                policy.stats.clear()
                model_ms -= extra.get("render_ms", 0)
                spent.update(extra)
                extra["note"] = policy.note
            spent["model_ms"] += model_ms
            if name in ("submit", "abandon", "escalate", "revert"):
                self.log(type="control", transaction=n, tool=name, args=args, model_ms=model_ms, **extra)
                return name, changed, spent
            self.edits += 1
            key = (self.tools.board.text, name, json.dumps(args, sort_keys=True))
            self.tools.ms.clear()
            t = time.monotonic()
            try:
                if key in self.useless:
                    raise Rejected(f"already tried on this exact board: {self.useless[key]}")
                result = {"ok": True, **self.tools.call(name, args)}
                changed, self.last_ok = changed | result["changed"], key
                if not result["changed"]:
                    self.useless.setdefault(key, "it changed nothing")
            except Rejected as e:
                result = {"ok": False, "reason": str(e)}
                self.useless.setdefault(key, str(e))
            if fingerprint(self.tools.work, boards=False) != self.rules:
                raise RuntimeError("project rules or schematics changed; stopping the run")
            self.results.append(dict(tool=name, args=args, **result))
            spent += self.tools.ms
            self.log(type="edit", transaction=n, tool=name, args=args, result=result, model_ms=model_ms,
                     total_ms=round((time.monotonic() - t) * 1000), **self.tools.ms, **extra)
        return "submit", changed, spent

    def finish_moves(self, n, spent):
        """Route what moves with route=false left without tracks: a half-routed board can never score well. Small nets first.
        If a shared rail lifted by those moves was routed earlier in the transaction and blocks them, retry with the rail last.
        False if a net stays without tracks."""
        b = self.tools.board
        moves = [r for r in self.results if r["ok"] and r["args"].get("route") is False]
        left = {net for r in moves for net in r["maybe_open"] if net not in b.zone_nets and not b.length(net)}
        if not left:
            return True

        def attempt(nets):
            args = {"nets": nets}
            self.tools.ms.clear()
            began = time.monotonic()
            try:
                res = {"ok": True, **self.tools.call("reroute_nets", args)}
            except Rejected as e:
                res = {"ok": False, "reason": str(e)}
            self.results[-1]["then_routed"] = res.get("nets", res)
            spent.update(self.tools.ms)
            self.log(type="finish_moves", transaction=n, tool="reroute_nets", args=args, result=res,
                     total_ms=round((time.monotonic() - began) * 1000), **self.tools.ms)
            return res

        ordered = sorted(left, key=lambda net: (len(b.pads[net]), net))
        result = attempt(ordered)
        if result["ok"] and all(self.tools.board.length(net) for net in left):
            return True
        rails = {net for r in moves for net in r["maybe_open"]
                 if net not in left and net not in b.zone_nets and len(b.pads[net]) > RAIL_PADS
                 and self.tools.scope.can_route(net) and self.tools.board.length(net)}
        if not rails:
            return False
        retry = ordered + sorted(rails, key=lambda net: (len(b.pads[net]), net))
        result = attempt(retry)
        return result["ok"] and all(self.tools.board.length(net) for net in left | rails)

    def finish(self, stop, done, start):
        """Export the best board with its zones refilled, then check that it still scores the same."""
        self.restore(self.best)
        out = copy_project(self.run_dir / "work", self.run_dir / "best")
        drc(out, save=True)
        final = score(Board(out), drc(out), self.tools.spec, self.start_drc)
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
    p.add_argument("--policy", choices=[*policies.POLICIES, "model", "manager-gemma"], default="scripted")
    p.add_argument("--model", help="model name on the server, for --policy model")
    p.add_argument("--images", action=argparse.BooleanOptionalAction, default=True, help="show the model pictures of the board")
    p.add_argument("--reasoning", default="none", help="reasoning_effort sent to the server; empty to leave it out")
    p.add_argument("--url", default="http://localhost:11434/v1", help="OpenAI-compatible endpoint")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--spec", help="Hybrid Layout Spec (JSON): edit scope, minimum track widths and differential pairs")
    for f in dataclasses.fields(Limits):
        p.add_argument("--" + f.name.replace("_", "-"), type=f.type, default=f.default)
    a = p.parse_args()
    if a.policy in ("model", "manager-gemma") and not a.model:
        p.error(f"--policy {a.policy} needs --model")
    if a.policy == "model":
        policy = Model(a.model, a.seed, a.images, a.reasoning, a.url)
    elif a.policy == "manager-gemma":
        policy = policies.Manager(a.seed, GemmaEscape(Model(a.model, a.seed, a.images, a.reasoning, a.url)))
    else:
        policy = policies.POLICIES[a.policy](a.seed)
    limits = dataclasses.replace(Limits(**{f.name: getattr(a, f.name) for f in dataclasses.fields(Limits)}), **getattr(policy, "limits", {}))
    print(json.dumps(Harness(a.project, a.run, limits, Spec.load(a.spec) if a.spec else None).run(policy), indent=1))


if __name__ == "__main__":
    main()
