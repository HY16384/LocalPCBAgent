"""Phase 3: Claude's drafts, adjusted by the engine, against the engine alone. Step 2 (PHASE3_PLAN.md): two dense blocks the engine was tuned on.
Step 4 (PHASE3_STEP4_PLAN.md): two blocks nobody here has tuned on, without the wiggle, each seed with a spec of its own that both arms work by.

    p3_arms.py check --step 4                free: the specs or the facts, and that no request holds anything private or a movable part's place
    p3_arms.py all --step 4                  every run that is not done, three at a time. Specs and drafts send facts and pictures to Claude: needs the user's permission
    p3_arms.py job TASK ARM --seed 0         one run: draft, routing, wiggle or engine
    p3_arms.py table --step 4                every finished board by the rubric, the pass rules a score can check, and what the drafts cost
    p3_arms.py blind --step 4                the finished boards under random letters in the step's folder; key.json says which is which
"""
import argparse, itertools, json, math, random, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
import c5_gate, p2_arms
from b2_blocks import RUBRIC, source
from p2_arms import ROOT, ROUNDS, SECONDS, better, refuse_private, run_direct
from p2_cleanup import OWNERS, SEEN, adjust, length
from pcb_agent import critic, direct, manager, render
from pcb_agent.board import Board
from pcb_agent.evaluate import drc, problems, routing_cost, score
from pcb_agent.project import board_file, copy_project
from pcb_agent.spec import Spec

SEEDS = 2
STEPS = {2: dict(out=ROOT / "runs/p3", tasks=("camera-block", "tof-block"), arms=("draft", "routing", "wiggle", "engine"), calls=125, usd=12),
         4: dict(out=ROOT / "runs/p4", tasks=("protector", "nrf-core"), arms=("draft", "routing", "engine"), calls=140, usd=13)}
WHOLE = ("done", "time", f"{direct.TURNS} requests are used")   # how a draft may end; a login, limit or network error is no draft
step = lambda task: next(s for s in STEPS.values() if task in s["tasks"])
tuned = lambda task: task in STEPS[2]["tasks"]
given = lambda task, who: json.loads((ROOT / f"runs/c5m/tasks/{who}/{task}/spec.json").read_text())
home = lambda task: ROOT / "runs/c5m/tasks/hand" / task if tuned(task) else p2_arms.OUT / "tasks" / task   # the hand-written rubric and the designer's numbers
reference = lambda task: json.loads((home(task) / "reference.json").read_text())
look = lambda task: c5_gate.look(task) if tuned(task) else (p2_arms.board(task), p2_arms.facts(task))
place = lambda task, seed, arm: step(task)["out"] / "runs" / f"{task}-s{seed}" / arm
done = lambda task, seed, arm: (place(task, seed, arm) / "done.json").exists()
frontier = lambda task: manager.Frontier(step(task)["out"] / "calls.jsonl", step(task)["calls"], max_usd=step(task)["usd"])


def spec(task, seed):
    """Step 2: what Claude wrote in Phase 1; on camera with the two owners its critic found. Step 4: what it wrote for this seed."""
    if not tuned(task):
        return json.loads(place(task, seed, "spec.json").read_text())
    d = given(task, "model")
    return {**d, "decouple": {**d["decouple"], **(OWNERS if task == "camera-block" else {})}}


def ask_spec(task, seed):
    if (p := place(task, seed, "spec.json")).exists():
        return
    folder, f = look(task)
    refuse_private(manager.text(f))
    answer, _, tries = frontier(task).spec(folder, f, task=task, seed_=seed, arm="spec")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.with_name("answer.json").write_text(json.dumps(dict(answer=answer, tries=tries), indent=1))
    if not answer:
        raise SystemExit(f"{task} s{seed}: no answer passed")
    p.write_text(json.dumps(manager.build(answer, folder, f, p2_arms.parts(task)), indent=1))
    print(f"{task} s{seed}: spec after {len(tries)}", flush=True)


def allowed(task):
    """Every set of owners the rubric accepts, the nearest pins in the designer's layout first. PHASE3_STEP4_PLAN.md, section 3."""
    base = RUBRIC[task]["decouple"]
    if task != "nrf-core":
        return [base]
    equal = ("C10", "C15", "C16", "C17")   # on one supply net: one to each of its pins, in any order
    return [{**base, **dict(zip(equal, pins)), "C22": c22, "C7": c7}
            for pins in itertools.permutations([base[c] for c in equal]) for c22 in ("U5.26", "U5.38") for c7 in ("U5.10", "U5.9")]


def owners(task, mine):
    """The accepted set that agrees with the most of the spec's own owners; the first where it leaves a choice open."""
    return max(allowed(task), key=lambda o: sum(mine.get(c) == pin for c, pin in o.items()))


def rubric(task, seed):
    """The hand-written spec with the owners the arms were given: on tof they swap C5 and C6, two equal capacitors on one supply."""
    mine = spec(task, seed)["decouple"]
    return Spec.parse({**json.loads((home(task) / "spec.json").read_text()), "decouple": mine if tuned(task) else owners(task, mine)})


def check(n):
    if n == 4:
        p2_arms.check(STEPS[n]["tasks"])
    for task in STEPS[n]["tasks"]:
        for seed in range(SEEDS):
            if not tuned(task) and not place(task, seed, "spec.json").exists():
                continue
            text = direct.brief(look(task)[1], spec(task, seed))
            refuse_private(text)
            mine, scored = spec(task, seed)["decouple"], rubric(task, seed).decouple
            print(f"{task} s{seed}: {len(text)} characters, nothing private; owners that differ from the score's: {({c: (mine.get(c), scored.get(c)) for c in {*mine, *scored} if mine.get(c) != scored.get(c)})}")


def ended(log):
    """Why a draft stopped. The harness only says "escalate"; the reason is in the last edit."""
    stop = log[-1]["stop"]
    return next(r["args"]["reason"] for r in reversed(log) if r.get("tool") == "escalate") if stop == "escalate" else stop


def job(task, arm, seed):
    (folder, f), out, began, rules = look(task), place(task, seed, arm), time.monotonic(), spec(task, seed)
    start = drc(board_file(folder))   # errors count from the scattered board, not from the designer's: what vanished with the rip-up must not hide new ones
    if arm == "draft":
        refuse_private(direct.brief(f, rules))
        run_direct(folder, f, rules, out / "run", start, ask=frontier(task), task=task, seed_=seed, arm=arm)
        result = dict(stop=ended([json.loads(l) for l in (out / "run/log.jsonl").read_text().splitlines()]))
        if result["stop"] not in WHOLE:
            raise SystemExit(f"{task} s{seed}: the draft was cut off: {result['stop']}")
        final = out / "run/best"
    elif arm == "engine":   # as arm C of Phase 2: 45 minutes in three runs, each from the best board of the last
        final = folder
        for k in range(ROUNDS + 1):
            critic.engine(final, out / f"round{k}", rules, start, SECONDS, seed + 100 * k)
            final = out / f"round{k}/best"
        result = {}
    else:
        result = adjust(arm, place(task, seed, "draft") / "best", out / "run", Spec.parse(rules), start, seed)
        final = out / "run/best"
    copy_project(final, out / "best")
    (out / "done.json").write_text(json.dumps(dict(seconds=round(time.monotonic() - began), stop=result.get("stop"))))
    print(f"{task} s{seed} {arm}: done, {json.loads((out / 'done.json').read_text())}", flush=True)


def every(n):
    todo = [(t, k, a) for k in range(SEEDS) for t in STEPS[n]["tasks"] for a in STEPS[n]["arms"] if not done(t, k, a)]
    if begun := [str(place(*j)) for j in todo if place(*j).exists()]:
        raise SystemExit(f"unfinished runs: look at them, then move them away: {begun}")
    for t, k in dict.fromkeys((t, k) for t, k, _ in todo if not tuned(t)):
        ask_spec(t, k)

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


def groups(n):
    return [(t, k) for t in STEPS[n]["tasks"] for k in range(SEEDS) if all(done(t, k, a) for a in STEPS[n]["arms"])]


def results(task, seed):
    """({arm: score}, {arm: its new errors and open connections in words}, routing outside the block, the arm whose board is the result: routing, or the wiggle where it is better)."""
    folder = look(task)[0]
    b0, start = Board(board_file(folder)), drc(board_file(folder))
    rest = routing_cost(b0) - sum(length(b0, n) for n in reference(task)["nets"])
    s, said = {}, {}
    for a in step(task)["arms"]:
        d = drc(p := board_file(place(task, seed, a) / "best"))
        s[a], said[a] = score(Board(p), d, rubric(task, seed), start), problems(d, start, limit=99)
    return s, said, rest, "wiggle" if "wiggle" in s and better(s["wiggle"], s["routing"], rest) else "routing"


def from_designer(task, b):
    """How far the parts stand from the designer's places, in mm, nearest first. A draft that nearly matches may be one Claude remembers."""
    human = Board(board_file(source(task)))
    return sorted(round(math.dist(b.poses[r][:2], human.poses[r][:2]), 1) for r in p2_arms.parts(task))


def table(n):
    level = lambda a, b: all(x <= y for x, y in zip(a[:2], b[:2]))   # no more errors added and no more open connections
    rows = [json.loads(l) for l in (STEPS[n]["out"] / "calls.jsonl").read_text().splitlines()]
    who = {r["n"]: (r["task"], r["seed_"]) for r in rows if r["type"] == "call"}
    finished = 0
    for t, k in groups(n):
        s, said, rest, kept = results(t, k)
        for a in s:
            b = Board(board_file(place(t, k, a) / "best"))
            print(f"{t} s{k} {a:8} {s[a][:4]} own cost {s[a][4] - rest:.1f}, vias {sum(map(b.vias, reference(t)['nets']))}, {(place(t, k, a) / 'done.json').read_text()}")
            for line in said[a]:
                print("     ", line)
            if not tuned(t):
                print("      mm from the designer's places:", from_designer(t, b))
        ok = not any(s[kept][:2])
        finished += ok
        usd = [r.get("list_price_usd") or 0 for r in rows if r["type"] == "reply" and who[r["n"]] == (t, k)]
        print(f"{t} s{k} -> the result is the {kept} board; finished {ok}; no more faults than routing only {level(s[kept], s['routing'])}, than the engine alone {level(s[kept], s['engine'])}; "
              f"beats the engine by score {better(s[kept], s['engine'], rest)}; {len(usd)} requests with its spec, {sum(usd):.2f} USD")
    print(f"finished {finished} of {len(groups(n))}; {len(who)} requests, {sum(r.get('list_price_usd') or 0 for r in rows):.2f} USD")


def blind(n):
    out, key = STEPS[n]["out"] / "blind", {}
    out.mkdir()   # a second draw would make the first ranking worthless
    for t, k in groups(n):
        arms = ["routing", "engine"] + ["wiggle"] * (results(t, k)[-1] == "wiggle")   # else the result is the routing board
        boards, scope = {a: Board(board_file(place(t, k, a) / "best")) for a in arms}, Spec.parse(spec(t, k)).scope
        x0, y0, x1, y1 = scope.place_bbox
        spread = lambda n: max(v := [length(b, n) for b in boards.values()]) - min(v)
        some = boards["routing"]
        nets = sorted((n for n in scope.allowed_nets if n not in some.zone_nets and len(some.pads[n]) > 1), key=spread, reverse=True)[:SEEN]
        common = dict(parts=scope.allowed_refs, fence=scope.place_bbox, bbox=[x0 - 2, y0 - 2, x1 + 2, y1 + 2], size=1400)
        (out / f"{t}-s{k}").mkdir()
        for x, a in zip("XYZ", random.SystemRandom().sample(arms, len(arms))):
            for side in render.sides(boards[a], scope.allowed_refs):
                render.render_to_png(boards[a], out / f"{t}-s{k}" / f"{x}-placement-{side}.png", dict(common, active_layer=side))
                render.render_to_png(boards[a], out / f"{t}-s{k}" / f"{x}-copper-{side}.png", dict(common, target=nets[0], blockers=nets[1:], side=side))
            key[f"{t}-s{k}/{x}"] = a
        print(f"{t} s{k}: {len(arms)} boards; white, cyan, magenta, lime:", nets)
    (out / "key.json").write_text(json.dumps(key, indent=1))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=("check", "all", "job", "table", "blind"))
    p.add_argument("task", nargs="?", choices=[t for s in STEPS.values() for t in s["tasks"]])
    p.add_argument("arm", nargs="?", choices=STEPS[2]["arms"])
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--step", type=int, choices=STEPS, default=4)
    a = p.parse_args()
    if a.what == "job":
        if not a.arm or a.arm not in step(a.task)["arms"]:
            p.error("which task and arm?")
        job(a.task, a.arm, a.seed)
    else:
        {"check": check, "all": every, "table": table, "blind": blind}[a.what](a.step)
