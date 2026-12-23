"""Phase 3, step 2 (PHASE3_PLAN.md): Claude's drafts of two dense blocks, adjusted by the engine, against the engine alone.

    p3_arms.py check                      free: the specs, and that no request holds anything private
    p3_arms.py all                        every run that is not done, three at a time. The drafts send facts and pictures to Claude: needs the user's permission
    p3_arms.py job TASK ARM --seed 0      one run: draft, routing, wiggle or engine
    p3_arms.py table                      every finished board by the rubric, the pass rules a score can check, and what the drafts cost
    p3_arms.py blind                      the finished boards under random letters in runs/p3/blind; key.json says which is which
"""
import argparse, json, random, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from p2_arms import ROOT, ROUNDS, SECONDS, better, refuse_private, run_direct
from p2_cleanup import OWNERS, SEEN, adjust, length
from c5_gate import look
from pcb_agent import critic, direct, manager, render
from pcb_agent.board import Board
from pcb_agent.evaluate import drc, routing_cost, score
from pcb_agent.project import board_file, copy_project
from pcb_agent.spec import Spec

OUT, TASKS, SEEDS, CALLS, USD = ROOT / "runs/p3", ("camera-block", "tof-block"), 2, 125, 12
ARMS = ("draft", "routing", "wiggle", "engine")
WHOLE = ("done", "time", f"{direct.TURNS} requests are used")   # how a draft may end; a login, limit or network error is no draft
given = lambda task, who: json.loads((ROOT / f"runs/c5m/tasks/{who}/{task}/spec.json").read_text())
reference = lambda task: json.loads((ROOT / f"runs/c5m/tasks/hand/{task}/reference.json").read_text())
place = lambda task, seed, arm: OUT / "runs" / f"{task}-s{seed}" / arm
done = lambda task, seed, arm: (place(task, seed, arm) / "done.json").exists()


def spec(task):
    """What Claude wrote in Phase 1; on camera with the two owners its critic found."""
    d = given(task, "model")
    return {**d, "decouple": {**d["decouple"], **(OWNERS if task == "camera-block" else {})}}


def rubric(task):
    """The hand-written spec with the owners the arms were given: on tof they swap C5 and C6, two equal capacitors on one supply."""
    return Spec.parse({**given(task, "hand"), "decouple": spec(task)["decouple"]})


def check():
    for task in TASKS:
        text = direct.brief(look(task)[1], spec(task))
        refuse_private(text)
        mine, hand = spec(task)["decouple"], given(task, "hand")["decouple"]
        print(f"{task}: {len(text)} characters, nothing private; owners that differ from the hand-written spec: {({c: (mine.get(c), hand.get(c)) for c in {*mine, *hand} if mine.get(c) != hand.get(c)})}")


def ended(log):
    """Why a draft stopped. The harness only says "escalate"; the reason is in the last edit."""
    stop = log[-1]["stop"]
    return next(r["args"]["reason"] for r in reversed(log) if r.get("tool") == "escalate") if stop == "escalate" else stop


def job(task, arm, seed):
    (folder, f), out, began = look(task), place(task, seed, arm), time.monotonic()
    start = drc(board_file(folder))
    if arm == "draft":
        refuse_private(direct.brief(f, spec(task)))
        run_direct(folder, f, spec(task), out / "run", start, ask=manager.Frontier(OUT / "calls.jsonl", CALLS, max_usd=USD), task=task, seed_=seed, arm=arm)
        result = dict(stop=ended([json.loads(l) for l in (out / "run/log.jsonl").read_text().splitlines()]))
        if result["stop"] not in WHOLE:
            raise SystemExit(f"{task} s{seed}: the draft was cut off: {result['stop']}")
        final = out / "run/best"
    elif arm == "engine":   # as arm C of Phase 2: 45 minutes in three runs, each from the best board of the last
        final = folder
        for k in range(ROUNDS + 1):
            critic.engine(final, out / f"round{k}", spec(task), start, SECONDS, seed + 100 * k)
            final = out / f"round{k}/best"
        result = {}
    else:
        result = adjust(arm, place(task, seed, "draft") / "best", out / "run", Spec.parse(spec(task)), start, seed)
        final = out / "run/best"
    copy_project(final, out / "best")
    (out / "done.json").write_text(json.dumps(dict(seconds=round(time.monotonic() - began), stop=result.get("stop"))))
    print(f"{task} s{seed} {arm}: done, {json.loads((out / 'done.json').read_text())}", flush=True)


def every():
    todo = [(t, k, a) for k in range(SEEDS) for t in TASKS for a in ARMS if not done(t, k, a)]
    if begun := [str(place(*j)) for j in todo if place(*j).exists()]:
        raise SystemExit(f"unfinished runs: look at them, then move them away: {begun}")

    def start(j):
        t, k, a = j
        return subprocess.run([sys.executable, __file__, "job", t, a, "--seed", str(k)]).returncode
    with ThreadPoolExecutor(3) as pool:
        first = {j: pool.submit(start, j) for j in sorted(todo, key=lambda j: j[2] == "engine") if j[2] in ("draft", "engine")}
        # waiting here, not in the pool, so that a draft's followers take no slot before it is done
        later = {}
        for t, k in dict.fromkeys((t, k) for t, k, _ in todo):
            if (t, k, "draft") in first:
                first[t, k, "draft"].result()
            if done(t, k, "draft"):
                later.update({j: pool.submit(start, j) for j in todo if j[:2] == (t, k) and j[2] in ("routing", "wiggle")})
        failed = [j for j, r in {**first, **later}.items() if r.result()]
    if failed:
        raise SystemExit(f"failed: {failed}")


def groups():
    return [(t, k) for t in TASKS for k in range(SEEDS) if all(done(t, k, a) for a in ARMS)]


def results(task, seed):
    """({arm: score}, routing outside the block, the arm whose board is Wiggle's result)."""
    b0, start = Board(board_file(look(task)[0])), drc(board_file(look(task)[0]))
    rest = routing_cost(b0) - sum(length(b0, n) for n in reference(task)["nets"])
    s = {a: score(Board(p), drc(p), rubric(task), start) for a in ARMS for p in [board_file(place(task, seed, a) / "best")]}
    return s, rest, "wiggle" if better(s["wiggle"], s["routing"], rest) else "routing"


def table():
    level = lambda a, b: all(x <= y for x, y in zip(a[:2], b[:2]))   # no more errors added and no more open connections
    rows = [json.loads(l) for l in (OUT / "calls.jsonl").read_text().splitlines()]
    who = {r["n"]: (r["task"], r["seed_"]) for r in rows if r["type"] == "call"}
    finished = 0
    for t, k in groups():
        s, rest, kept = results(t, k)
        for a in ARMS:
            b = Board(board_file(place(t, k, a) / "best"))
            print(f"{t} s{k} {a:8} {s[a][:4]} own cost {s[a][4] - rest:.1f}, vias {sum(map(b.vias, reference(t)['nets']))}, {(place(t, k, a) / 'done.json').read_text()}")
        ok = not any(s[kept][:2])
        finished += ok
        usd = [r.get("list_price_usd") or 0 for r in rows if r["type"] == "reply" and who[r["n"]] == (t, k)]
        print(f"{t} s{k} -> Wiggle's result is the {kept} board; finished {ok}; no more faults than routing only {level(s[kept], s['routing'])}, than the engine alone {level(s[kept], s['engine'])}; "
              f"beats the engine by score {better(s[kept], s['engine'], rest)}; draft {len(usd)} requests, {sum(usd):.2f} USD")
    print(f"finished {finished} of {len(groups())}; {len(who)} requests, {sum(r.get('list_price_usd') or 0 for r in rows):.2f} USD")


def blind():
    out, key = OUT / "blind", {}
    out.mkdir()   # a second draw would make the first ranking worthless
    for t, k in groups():
        arms = ["routing", "engine"] + ["wiggle"] * (results(t, k)[2] == "wiggle")   # else Wiggle's result is the routing board
        boards, scope = {a: Board(board_file(place(t, k, a) / "best")) for a in arms}, rubric(t).scope
        x0, y0, x1, y1 = scope.place_bbox
        spread = lambda n: max(v := [length(b, n) for b in boards.values()]) - min(v)
        some = boards["routing"]
        nets = sorted((n for n in scope.allowed_nets if n not in some.zone_nets and len(some.pads[n]) > 1), key=spread, reverse=True)[:SEEN]
        common = dict(parts=scope.allowed_refs, fence=scope.place_bbox, bbox=[x0 - 2, y0 - 2, x1 + 2, y1 + 2], size=1400)
        (out / f"{t}-s{k}").mkdir()
        for x, a in zip("XYZ", random.SystemRandom().sample(arms, len(arms))):
            for side in render.sides(boards[a], scope.allowed_refs):
                render.render_to_png(boards[a], out / f"{t}-s{k}" / f"{x}-placement-{side}.png", dict(common, active_layer=side))
            render.render_to_png(boards[a], out / f"{t}-s{k}" / f"{x}-copper.png", dict(common, target=nets[0], blockers=nets[1:]))
            key[f"{t}-s{k}/{x}"] = a
        print(f"{t} s{k}: {len(arms)} boards; white, cyan, magenta, lime:", nets)
    (out / "key.json").write_text(json.dumps(key, indent=1))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=("check", "all", "job", "table", "blind"))
    p.add_argument("task", nargs="?", choices=TASKS)
    p.add_argument("arm", nargs="?", choices=ARMS)
    p.add_argument("--seed", type=int, default=0)
    a = p.parse_args()
    if a.what == "job" and not a.arm:
        p.error("which task and arm?")
    {"check": check, "all": every, "table": table, "blind": blind, "job": lambda: job(a.task, a.arm, a.seed)}[a.what]()
