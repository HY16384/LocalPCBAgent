"""One block from a board folder to a stitched result: spec, draft, routing cleanup, evaluation, a fix if one is needed, stitching. PHASE4_PLAN.md.

    OUT/input.json  start/  spec.json  draft/  routed/  refined/1/ ...  stitched/  result.json  calls.jsonl

Every stage writes its done.json last. Running again skips finished stages, so no request is paid for twice, and goes on where a stage was cut off.
The board that came in is only read. To reroute later start from routed/best or refined/N/best: stitched/ holds vias that would be in the way.
"""
import base64
import contextlib
import fcntl
import json
import re
import tempfile
import time
from pathlib import Path

from . import critic, direct, manager, reviewer
from .board import Board, unlock
from .evaluate import drc, problems, score
from .loop import Harness, Limits
from .policies import Scripted
from .project import board_file, copy_project, fingerprint
from .spec import Spec
from .stitch import stitch

DRAFT_S, CLEAN_S, ENGINE_S, ENGINE_RUNS = 2700, 900, 900, 3
FIX_TURNS, FIX_S, FIX_CLEAN_S = 8, 900, 300
REVIEW_STARTS_FIXES = False   # Tier 2 is only reported: on 8 ranked boards it named real flaws, but asked for a fix on all 4 the user had chosen (PHASE4_PLAN.md, section 5). A fault of Tier 1 or --fix starts a fix
WORDS = Path(__file__).resolve().parent.parent / "private_words.txt"   # one a line, never committed: names, customers, products
PRIVATE = re.compile(r"/home/|/Users/|[A-Za-z]:\\Users|[\w.+-]+@[\w-]+\.\w+")
OPTIONS = ("ics", "stay", "parts", "unlock", "engine_only")   # what makes it another job


class Stop(Exception):
    """Nothing is broken, but the run cannot go on now. The text says why and what to do."""


class Private(Exception):
    pass


def private_words():
    return [w.strip() for w in WORDS.read_text().splitlines() if w.strip()] if WORDS.exists() else []


def guard(*texts):
    """Raises Private if a text for the model holds a path, an e-mail address or one of the private words."""
    words = private_words()
    for t in texts:
        if hit := PRIVATE.search(t):
            raise Private(f"not sent: the request holds {hit[0]!r}")
        if hit := next((w for w in words if w.lower() in t.lower()), None):
            raise Private(f"not sent: the request holds the private word {hit!r}")


def cleanup(draft, out, spec, start_drc, seconds=CLEAN_S):
    """Reroute only. max_non_improving=1 takes a reroute that does not help back at once, so every step starts from the best board."""
    h = Harness(draft, out, Limits(max_non_improving=1, stall_limit=10 ** 6, transactions=10 ** 6, seconds=seconds), spec, start_drc)
    policy = Scripted()
    policy.tools = h.tools
    r = h.run(policy)
    if Board(board_file(draft)).poses != Board(board_file(out / "best")).poses:
        raise RuntimeError(f"{out}: a part moved")
    return r


def last_best(run):
    """The folder of the best board of a harness run, also of one that was killed; None if it never scored one."""
    if (run / "best/").exists() and (run / "log.jsonl").exists() and '"type": "finish"' in (run / "log.jsonl").read_text():
        return run / "best"
    rows = [json.loads(l) for l in (run / "log.jsonl").read_text().splitlines() if l.endswith("}")] if (run / "log.jsonl").exists() else []
    return next((run / "snapshots" / r["snapshot"] for r in reversed(rows) if r["type"] == "start" or r.get("verdict") in ("best", "reverted_to_best")), None)


class Job:
    def __init__(self, folder, out, ics=(), stay=(), parts=(), unlock=(), engine_only=False, rounds=1, max_calls=60, max_usd=5, frontier=None, popen=None, say=print):
        self.src, self.out, self.rounds, self.say, self.engine_only = Path(folder).resolve(), Path(out).resolve(), rounds, say, engine_only
        self.options = dict(zip(OPTIONS, (list(ics), list(stay), list(parts), list(unlock), engine_only)))
        self.frontier = frontier or manager.Frontier(self.out / "calls.jsonl", max_calls, max_usd=max_usd, guard=guard)
        self.popen = dict(popen=popen) if popen else {}
        self.start = self.out / "start"
        if not (ics or stay):
            raise Stop("name the block's chips with --ics, or with --stay if they do not move")
        if self.out == self.src or self.out in self.src.parents:
            raise Stop("--out must be a folder of its own")

    # --- stages ---

    def begin(self):
        """The working copy, with the named nets unlocked, and what the board says about the block."""
        job, note = dict(board=fingerprint(self.src), **self.options), self.out / "input.json"
        if note.exists() and (old := json.loads(note.read_text())) != job:
            raise Stop(f"{self.out} belongs to another job: {[k for k in job if job[k] != old.get(k)]} changed. Give a new --out")
        if not note.exists():
            if other := [p.name for p in self.out.iterdir() if p.name not in ("lock", "start")]:
                raise Stop(f"{self.out} holds no job of this command, but {other}. Give an empty --out")
            pcb = copy_project(self.src, self.start)
            if n := unlock(pcb, self.options["unlock"]):
                self.say(f"unlocked {n} pieces of copper on {len(self.options['unlock'])} nets, in the working copy only")
        self.start_drc = drc(board_file(self.start))
        self.facts = manager.facts(self.start, self.options["ics"], self.options["stay"], self.options["parts"])
        if self.options["parts"]:   # a block no answer can make right, such as one on locked nets, must not cost a request
            manager.build(manager.rule(self.facts), self.start, self.facts, self.facts["parts"])
        note.write_text(json.dumps(job, indent=1))

    def write_spec(self):
        p = self.out / "spec.json"
        if not p.exists():
            if self.engine_only:
                answer, tries = manager.rule(self.facts), []
                spec = manager.build(answer, self.start, self.facts, self.facts.get("parts"))
            else:
                answer, spec, tries = self.frontier.spec(self.start, self.facts, stage="spec")
            (self.out / "answer.json").write_text(json.dumps(dict(answer=answer, tries=tries), indent=1))
            if not spec:
                raise Stop(f"none of the spec's answers passed: {tries[-1].get('error')}. See answer.json")
            p.write_text(json.dumps(spec, indent=1))
        self.spec = json.loads(p.read_text())
        self.say(f"spec: {len(self.spec['scope']['allowed_refs'])} parts, {len(self.spec['scope']['allowed_nets'])} nets")

    def edit(self, out, start, turns, seconds, todo=()):
        """The model edits the board, in one conversation. One that was cut off goes on from its best board with the requests it has left. Returns why it ended."""
        if (out / "ended.txt").exists():
            return (out / "ended.txt").read_text()
        runs = sorted(out.glob("run*"), key=lambda p: int(p.name[3:]))
        rows = [json.loads(l) for r in runs if (r / "log.jsonl").exists() for l in (r / "log.jsonl").read_text().splitlines() if l.endswith("}")]
        left = turns - sum(r.get("requests", 0) for r in rows if r["type"] in ("edit", "control"))
        folder = next((b for r in reversed(runs) if (b := last_best(r))), start)
        why = f"{turns} requests are used"
        if left > 0:
            run = out / f"run{len(runs) + 1}"
            talk = manager.Talk(self.frontier, direct.brief(self.facts, self.spec, todo), stage=out.relative_to(self.out).parts[0], **self.popen)
            try:
                policy = direct.Direct(talk, left)
                stop = Harness(folder, run, Limits(seconds=seconds, **policy.limits), Spec.parse(self.spec), self.start_drc, newest=bool(todo)).run(policy)["stop"]
            finally:
                talk.close()
            if stop == "escalate":
                log = [json.loads(l) for l in (run / "log.jsonl").read_text().splitlines()]
                why = next(r["args"]["reason"] for r in reversed(log) if r.get("tool") == "escalate")
                if why != "done" and why != f"{left} requests are used":
                    raise Stop(f"{out.name} was cut off: {why}. Its best board is kept; run the same command again to go on")
            else:
                why = stop
            folder = run / "best"
        copy_project(folder, out / "best")
        (out / "ended.txt").write_text(why)
        return why

    def stage(self, name, work):
        """Run `work(folder)` once. What it returns goes into done.json."""
        p = self.out / name
        if not (p / "done.json").exists():
            p.mkdir(parents=True, exist_ok=True)
            began = time.monotonic()
            r = work(p)
            (p / "done.json").write_text(json.dumps(dict(r or {}, seconds=round(time.monotonic() - began)), indent=1))
        r = json.loads((p / "done.json").read_text())
        self.say(f"{name}: " + ", ".join(f"{k} {v}" for k, v in r.items() if k in ("ended", "kept", "why", "seconds")))
        return r

    def _draft(self, p):
        return dict(ended=self.edit(p, self.start, direct.TURNS, DRAFT_S))

    def _reroute(self, p, board, seconds):
        """The cleanup, begun afresh if it was cut off: it costs nothing but time."""
        if (p / "ended.txt").exists():
            return
        k = len([*p.glob("run*")]) + 1
        cleanup(board, p / f"run{k}", Spec.parse(self.spec), self.start_drc, seconds)
        copy_project(p / f"run{k}/best", p / "best")
        (p / "ended.txt").write_text("rerouted")

    def _engine(self, p):
        board = self.start
        for k in range(ENGINE_RUNS):
            run = p / f"round{k}"
            if not (run / "best").exists():
                if run.exists():
                    run.rename(p / f"cut-{int(time.time())}")
                critic.engine(board, run, self.spec, self.start_drc, ENGINE_S, 100 * k)
            board = run / "best"
        copy_project(board, p / "best")

    # --- the gate ---

    def faults(self, board):
        return reviewer.faults(board, self.spec, self.start, self.start_drc)

    def evaluate(self, board, ask=True):
        """Tier 1, then Tier 2: {faults, review, todo}. `todo` is what a fix round has to do; empty means that the board may go on to stitching."""
        t = self.faults(board)
        r = reviewer.review(self.frontier, board, self.spec, self.facts, t, self.start_drc, stage="review") if ask else None
        return dict(faults=t, review=r, todo=self._todo(t, r["issues"] if r else []))

    def _todo(self, t, issues):
        return [*reviewer.found(t), *(f"{', '.join([*i['parts'], *i['nets']])}: {i['wrong']} {i['fix']}" for i in issues if REVIEW_STARTS_FIXES)]

    def refine(self, k, board, todo, by):
        """One fix round in refined/k: {kept, why, todo}. The board that went in stays where it is, so a refused fix leaves nothing to undo."""
        p = self.out / f"refined/{k}"
        ask = p / "ask.json"
        if not ask.exists():
            p.mkdir(parents=True, exist_ok=True)
            ask.write_text(json.dumps(dict(by=by, todo=todo, board=str(board.relative_to(self.out))), indent=1))

        def work(p):
            self.edit(p / "edit", board, FIX_TURNS, FIX_S, todo)
            self._reroute(p, p / "edit/best", FIX_CLEAN_S)
            old, new = self.faults(board), self.faults(p / "best")
            if board_file(p / "best").read_bytes() == board_file(board).read_bytes():
                return dict(by=by, kept=False, why="nothing changed", todo=[])
            if reviewer.more(new, old):
                return dict(by=by, kept=False, why=f"more faults than before: {[x for x in reviewer.found(new) if x not in reviewer.found(old)]}", todo=[])
            if by == "user":
                return dict(by=by, kept=True, why="your fix, and no more faults than before", todo=self._todo(new, []))
            if reviewer.fewer(new, old):
                again = self.evaluate(p / "best") if k < self.rounds else dict(todo=self._todo(new, []))
                return dict(by=by, kept=True, why="fewer faults than before", **again)
            c = reviewer.compare(self.frontier, board, p / "best", self.spec, self.facts, self.start_drc, dict(before=old, after=new), stage="compare")
            return dict(by=by, kept=c["better"] == "after", why=c["why"], compared=c, todo=self._todo(new, c["issues"]) if c["better"] == "after" else [])   # a refused fix ends the rounds
        return self.stage(f"refined/{k}", work)

    def finish(self, board):
        """Stitch the chosen board and say what the result holds. Done again when a later fix has changed which board that is."""
        p, source = self.out / "stitched", str(board.relative_to(self.out))
        if not (p / "done.json").exists() or json.loads((p / "done.json").read_text())["board"] != source:
            (p / "done.json").unlink(missing_ok=True)
            p.mkdir(exist_ok=True)
            r = stitch(board, p / "best", Spec.parse(self.spec))
            d = drc(pcb := board_file(p / "best"), save=True)   # with its pours filled
            t = reviewer.faults(p / "best", self.spec, self.start, self.start_drc, d)
            if reviewer.more(t, self.faults(board)):
                raise RuntimeError(f"stitching made the board worse: {reviewer.found(t)}")
            (p / "done.json").write_text(json.dumps(dict(board=source, stitched=r, faults=t, score=score(Board(pcb), d, Spec.parse(self.spec), self.start_drc), problems=problems(d, self.start_drc, limit=99, scope=Spec.parse(self.spec).scope)), indent=1))
        r = json.loads((p / "done.json").read_text())
        rows = [json.loads(l) for l in self.frontier.ledger.read_text().splitlines()] if self.frontier.ledger.exists() else []
        r |= dict(requests=sum(x["type"] == "call" for x in rows), usd=round(sum(x.get("list_price_usd") or 0 for x in rows), 2))
        (self.out / "result.json").write_text(json.dumps(r, indent=1))
        self.say(f"stitched/best, from {source}: {r['stitched']['before'] - r['stitched']['after']} of {r['stitched']['before']} pour openings closed")
        self.say("faults: " + ("; ".join([*reviewer.found(r["faults"]), *r["faults"]["pours"]]) or "none"))
        self.say(f"{r['requests']} requests, ${r['usd']:.2f} at list price")
        return p / "best"

    # --- all of it ---

    def run(self, fix=None, pause=False):
        """The final board's folder, or None if it stopped before stitching."""
        with self.alone():
            self.begin()
            self.write_spec()
            if self.engine_only:
                if fix:
                    raise Stop("--fix needs Claude, so it cannot go with --engine-only")
                self.stage("engine", self._engine)
                board, todo = self.out / "engine/best", []
            else:
                self.stage("draft", self._draft)
                self.stage("routed", lambda p: self._reroute(p, self.out / "draft/best", CLEAN_S))
                board, todo = self.out / "routed/best", []
            review = board.parent / "review.json"
            if not review.exists():
                review.write_text(json.dumps(self.evaluate(board, ask=not self.engine_only), indent=1))
            first = json.loads(review.read_text())
            self.say(f"evaluation: {'; '.join(reviewer.found(first['faults'])) or 'no faults'}" + (f". The reviewer: {first['review']['seen']}" if first["review"] else ""))
            for i in first["review"]["issues"] if first["review"] else []:
                self.say(f"  it would change {', '.join([*i['parts'], *i['nets']])}: {i['wrong']} {i['fix']}")
            if first["review"] and first["review"]["issues"] and not REVIEW_STARTS_FIXES and not fix:
                self.say("  none of this starts a fix by itself. For one: --fix \"what to change\"")
            if not self.engine_only:
                board, todo = self.rework(board, first["todo"], fix)
            for x in todo:
                self.say(f"still open: {x}")
            if pause:
                self.say(f"stopped before stitching. Look at {board}, then run again without --pause-before-stitch, or with --fix \"what to change\"")
                return None
            return self.finish(board)

    def rework(self, board, todo, fix):
        """Every fix round that is done, cut off, due, or asked for by the user: (the board to go on with, what is still wrong with it)."""
        k, automatic = 0, 0
        while True:
            k += 1
            p = self.out / f"refined/{k}"
            if (p / "ask.json").exists():
                ask = json.loads((p / "ask.json").read_text())
                if ask["by"] == "user" and [fix] == ask["todo"] and not (p / "done.json").exists():
                    fix = None   # the same command again after it was cut off, not a second wish
                by, wanted = ask["by"], ask["todo"]
            elif fix:
                by, wanted, fix = "user", [fix], None
            elif todo and automatic < self.rounds:
                by, wanted = "review", todo
            else:
                return board, todo
            automatic += by != "user"
            r = self.refine(k, board, wanted, by)
            if r["kept"]:
                board = p / "best"
            todo = r["todo"]

    @contextlib.contextmanager
    def alone(self):
        self.out.mkdir(parents=True, exist_ok=True)
        with open(self.out / "lock", "w") as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Stop(f"another run is at work in {self.out}") from None
            yield

    # --- without sending anything ---

    def dry_run(self):
        """Print and save in sent/ what would go out: the spec's request as it is, and the first message of the draft and of the review under a rule-made spec, because Claude's own is not written yet."""
        with self.alone():
            self.begin()
            sent, spec = self.out / "sent", manager.build(manager.rule(self.facts), self.start, self.facts, self.facts.get("parts"))
            sent.mkdir(exist_ok=True)
            self.spec, shown = spec, []

            class Caught(Exception):
                pass

            def ask(cmd, input, **_):
                shown.append((cmd[cmd.index("--system-prompt") + 1], json.loads(input)["message"]["content"] if input.startswith("{") else [dict(type="text", text=input)]))
                raise Caught

            class Silent:
                """An open conversation that keeps the first message and answers nothing."""
                def __init__(self, cmd, **_):
                    self.system, self.stdin, self.stdout = cmd[cmd.index("--system-prompt") + 1], self, ()

                def write(self, line):
                    shown.append((self.system, json.loads(line)["message"]["content"]))

                flush = close = kill = wait = lambda self, *_: None

            with tempfile.TemporaryDirectory() as tmp:
                free = manager.Frontier(Path(tmp) / "none.jsonl", 9, run=ask, guard=guard)
                with contextlib.suppress(Caught):
                    free.spec(self.start, self.facts)
                talk = manager.Talk(free, direct.brief(self.facts, spec), popen=Silent)
                try:
                    Harness(self.start, Path(tmp) / "run", Limits(**direct.Direct.limits), Spec.parse(spec), self.start_drc).run(direct.Direct(talk, 1))
                finally:
                    talk.close()
                with contextlib.suppress(Caught):
                    reviewer.review(free, self.start, spec, self.facts, self.faults(self.start), self.start_drc, self.start_drc)
            files = []
            for (system, blocks), name in zip(shown, ("1-spec", "2-draft-first-message", "3-review"), strict=True):
                n, rows = 0, ["SYSTEM PROMPT", system, "", "MESSAGE"]
                for b in blocks:
                    if b["type"] == "image":
                        n += 1
                        files.append(sent / f"{name}-picture{n}.png")
                        files[-1].write_bytes(base64.b64decode(b["source"]["data"]))
                    rows.append(b["text"] if b["type"] == "text" else f"[{files[-1].name}]")
                files.append(sent / f"{name}.txt")
                files[-1].write_text("\n".join(rows))
            self.say(manager.text(self.facts))
            self.say(f"""
NOTHING WAS SENT. The above is the message of the first request, word for word. Privacy check passed: no path, no e-mail address, and none of the {len(private_words())} words in {WORDS.name}.

Goes out: references, values, part numbers, footprints and net names of {len(self.facts['movable']) + len(self.facts['fixed'])} parts; positions of the parts that stay; how far apart parts are drawn in the schematic; then, for the draft, positions of the parts that move and pictures of the area, which also show other parts, pads and tracks there.
Stays here: schematics, title block, file names, the rest of the project.
Files, to read what each request looks like (2 and 3 with a rule-made spec in place of Claude's):""")
            for p in files:
                self.say(f"  {p}")
            return files
