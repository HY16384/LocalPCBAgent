"""Phase 2: three arms on the blocks of b2_blocks.FRESH, from the same scattered start, scored by one hand-written rubric (runs/p2/tasks/*/spec.json).

A: the model edits the board itself. B: the model writes the spec, the engine works by it, the critic looks at the result. C: the engine by the rule spec.
A and B share one spec per task and seed, and its price counts for both. B and C get 15 minutes of engine, then twice 15 more; A up to 45 minutes or 30 requests.
Every call goes into runs/p2/calls.jsonl under one cap.

    p2_arms.py check                       free: the facts name every movable part of each task and none of their positions; writes the requests to runs/p2/show
    p2_arms.py smoke [--turns 5]           arm A on the camera block, to see what a turn costs. Sends facts and pictures: needs the user's permission
    p2_arms.py group TASK --seed 0         the spec, then A, B and C side by side, so that they share the machine's load. Same permission
    p2_arms.py arm TASK A|B|C --seed 0     one arm, on a spec that is there
    p2_arms.py table                       every finished board by the rubric, and what each arm cost
    p2_arms.py blind                       pictures of the finished boards under random letters in runs/p2/blind; key.json says which is which
"""
import argparse, collections, json, random, re, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from c5_gate import ROOT, look
from b2_blocks import FRESH, STAYS
from pcb_agent import clean, critic, direct, manager
from pcb_agent.board import Board
from pcb_agent.evaluate import VIA_COST_MM, drc, routing_cost, score
from pcb_agent.loop import Harness, Limits
from pcb_agent.project import board_file, copy_project
from pcb_agent.spec import Spec

OUT, ARMS, SECONDS, ROUNDS = ROOT / "runs/p2", "ABC", 900, 2   # ROUNDS: after the first run
CALLS, USD, STILL, TIE = 225, 25, 5, .02   # STILL: requests at the end in which a gain of more than TIE, or a better tier, says arm A was stopped early
PRICE = dict(input=4, output=20, read=.2)   # USD per million tokens, claude-opus-5-6
PRIVATE = re.compile(r"/home/|/Users/|[\w.]+@[\w-]+\.\w+")

board = lambda task: OUT / "tasks" / task / "board"
place = lambda task, seed: OUT / f"runs/{task}-s{seed}"
frontier = lambda: manager.Frontier(OUT / "calls.jsonl", CALLS, max_usd=USD)


def facts(task):
    return manager.facts(board(task), FRESH[task][1], STAYS.get(task, ()))


def parts(task):
    return [*FRESH[task][1], *FRESH[task][2]]


def refuse_private(*texts):
    if hit := next((m for t in texts for m in [PRIVATE.search(t)] if m), None):
        raise SystemExit(f"not sent: the request holds {hit.group()!r}")


def check(tasks=FRESH):
    for task in tasks:
        f, refs, rubric = facts(task), parts(task), Spec.load(OUT / "tasks" / task / "spec.json")
        told, b = manager.text(f), Board(board_file(board(task)))
        if missing := [r for r in refs if r not in f["movable"]]:
            raise SystemExit(f"{task}: the facts leave out {missing}")
        human = Board(board_file(next((OUT / "src").glob(FRESH[task][0]))))
        at = [f"{b_.poses[r][0]:.1f}, {b_.poses[r][1]:.1f}" for b_ in (b, human) for r in refs]
        if leaked := [p for p in at if p in told]:
            raise SystemExit(f"{task}: the facts tell a movable part's position: {leaked}")
        rule = manager.build(manager.rule(f), board(task), f, refs)
        refuse_private(told, direct.brief(f, rule))
        out = OUT / "show" / task
        out.mkdir(parents=True, exist_ok=True)
        (out / "spec-request.txt").write_text(manager.PROMPT + "\n\n---\n\n" + told)
        (out / "direct-brief.txt").write_text(direct.brief(f, rule))
        want, got = rubric.decouple, rule["decouple"]
        print(f"{task}: {len(refs)} parts named, none placed; {len(told)} characters. Start {score(b, drc(board_file(board(task))), rubric)}\n"
              f"   the rule spec finds {sum(got.get(c) == o for c, o in want.items())} of {len(want)} owners; widths {[(r['nets'], r['min_width_mm']) for r in rule['hard_constraints']['net_width']]}")


def run_direct(folder, f, spec, out, start_drc, turns=direct.TURNS, seconds=(1 + ROUNDS) * SECONDS, ask=None, **note):
    talk = manager.Talk(ask or frontier(), direct.brief(f, spec), **note)
    try:
        policy = direct.Direct(talk, turns)
        return Harness(folder, out, Limits(seconds=seconds, **policy.limits), Spec.parse(spec), start_drc).run(policy)
    finally:
        talk.close()


def shared_spec(task, seed):
    p = place(task, seed) / "spec.json"
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        f = facts(task)
        refuse_private(manager.text(f))
        answer, _, tries = frontier().spec(board(task), f, task=task, seed_=seed, arm="AB")
        (p.parent / "answer.json").write_text(json.dumps(dict(answer=answer, tries=tries), indent=1))
        if not answer:
            raise SystemExit(f"{task} seed {seed}: no answer passed")
        p.write_text(json.dumps(manager.build(answer, board(task), f, parts(task)), indent=1))
    return json.loads(p.read_text())


def arm(task, name, seed):
    out, folder, f = place(task, seed) / name, board(task), facts(task)
    base, began = drc(board_file(folder)), time.monotonic()
    if name == "A":
        run_direct(folder, f, json.loads((place(task, seed) / "spec.json").read_text()), out / "run", base, task=task, seed_=seed, arm="A")
        final = out / "run/best"
    else:
        spec = json.loads((place(task, seed) / "spec.json").read_text()) if name == "B" else manager.build(manager.rule(f), folder, f, parts(task))
        critic.engine(folder, out / "round0", spec, base, SECONDS, seed)
        final, used = out / "round0/best", 0
        if name == "B":
            used = sum("best" in r for r in critic.improve(frontier(), final, spec, f, base, out / "critic", drc, ROUNDS, SECONDS, seed, task=task, seed_=seed, arm="B"))
            final, spec = out / "critic/best", json.loads((out / "critic/spec.json").read_text())
        for k in range(used + 1, ROUNDS + 1):   # C, and what a critic that is done early leaves over
            critic.engine(final, out / f"round{k}", spec, base, SECONDS, seed + 100 * k)
            final = out / f"round{k}/best"
    copy_project(final, out / "best")
    (out / "done.json").write_text(json.dumps(dict(seconds=round(time.monotonic() - began))))
    print(f"{task} {name} seed {seed}: done", flush=True)


def group(task, seed):
    shared_spec(task, seed)
    todo = [n for n in ARMS if not (place(task, seed) / n / "done.json").exists()]
    if begun := [n for n in todo if (place(task, seed) / n).exists()]:
        raise SystemExit(f"unfinished runs of {begun}: look at them, then move them away")
    runs = [subprocess.Popen([sys.executable, __file__, "arm", task, n, "--seed", str(seed)]) for n in todo]
    if any([p.wait() for p in runs]):
        raise SystemExit(1)


def elsewhere(task):
    """The mm of routing outside the block, which no arm may change. The score counts it, and 2% of a whole board would hide what an arm did."""
    b, ref = Board(board_file(board(task))), json.loads((OUT / "tasks" / task / "reference.json").read_text())
    return routing_cost(b) - sum(b.length(n) + VIA_COST_MM * b.vias(n) for n in ref["nets"])


def late_gain(log, rest):
    """Whether a limit stopped arm A while it was still getting materially better, in its last STILL requests: (yes or no, best score before them, best score, requests).
    A run that ended itself with "done" was not stopped."""
    asked, bests, ended = 0, [(0, None)], False
    for r in log:
        if r["type"] == "start":
            bests = [(0, r["score"])]
        elif r["type"] in ("edit", "control"):
            asked += r.get("requests", 0)
            ended = r["tool"] == "escalate" and r["args"]["reason"] == "done"
        elif r["type"] == "transaction":
            bests.append((asked, r["best"]))
    before, end = [s for n, s in bests if n <= max(asked - STILL, 0)][-1], bests[-1][1]
    return not ended and better(end, before, rest), before, end, asked


def better(a, b, rest):
    """Whether score a beats score b by a tier, or by more than TIE of the block's own cost."""
    return list(a[:4]) < list(b[:4]) or list(a[:4]) == list(b[:4]) and a[4] - rest < (b[4] - rest) * (1 - TIE)


def table():
    ledger = [json.loads(l) for l in (OUT / "calls.jsonl").read_text().splitlines()] if (OUT / "calls.jsonl").exists() else []
    who = {r["n"]: (r.get("task"), r.get("seed_"), r.get("arm")) for r in ledger if r["type"] == "call"}
    spent = collections.defaultdict(collections.Counter)
    for r in (r for r in ledger if r["type"] == "reply"):
        u = r.get("usage") or {}
        spent[who[r["n"]]].update(requests=1, usd=r.get("list_price_usd") or 0, input=u.get("input_tokens", 0), cache_read=u.get("cache_read_input_tokens", 0),
                                  cache_write=u.get("cache_creation_input_tokens", 0), output=u.get("output_tokens", 0))

    def row(job):
        task, seed, n = job
        rubric, ref, p = Spec.load(OUT / "tasks" / task / "spec.json"), json.loads((OUT / "tasks" / task / "reference.json").read_text()), board_file(place(task, seed) / n / "best")
        b, pads = Board(p), collections.defaultdict(list)
        for q in (q for ps in b.pads.values() for q in ps):
            pads[q.ref].append(q)
        cost = spent[task, seed, n] + (spent[task, seed, "AB"] if n in "AB" else collections.Counter())
        out = dict(score=score(b, drc(p), rubric, drc(board_file(board(task)))), elsewhere=round(elsewhere(task), 1), nets_mm=round(sum(b.length(m) + VIA_COST_MM * b.vias(m) for m in ref["nets"]), 1), designer_mm=ref["routing_mm"],
                   vias=sum(b.vias(m) for m in ref["nets"]), caps={r: round(clean._stray(b, pads[r], pads, o), 1) for r, o in rubric.decouple.items()}, broken=[w for _, w in rubric.violations(b)],
                   minutes=round(json.loads((p.parent.parent / "done.json").read_text())["seconds"] / 60), cost={k: round(v, 3) for k, v in cost.items()})
        if n == "A":
            still, before, end, asked = late_gain([json.loads(l) for l in (place(task, seed) / "A/run/log.jsonl").read_text().splitlines()], elsewhere(task))
            out.update(stopped_early=still, best_before_last=(before, end), requests=asked)
        return job, out
    jobs = [(t, k, n) for t in FRESH for k in range(9) for n in ARMS if (place(t, k) / n / "done.json").exists()]
    with ThreadPoolExecutor(4) as pool:
        rows = dict(pool.map(row, jobs))
    for (t, k, n), r in rows.items():
        print(f"{t} s{k} {n}: {json.dumps(r)}")
    for x, y in (("B", "A"), ("B", "C")):
        pairs = [(rows[t, k, x], rows[t, k, y]) for t, k, n in jobs if n == x and (t, k, y) in rows]
        marked = sum(better(a["score"], b["score"], a["elsewhere"]) and b.get("stopped_early", False) for a, b in pairs)   # arm A might have caught up: no win
        won, lost = sum(better(a["score"], b["score"], a["elsewhere"]) for a, b in pairs) - marked, sum(better(b["score"], a["score"], a["elsewhere"]) for a, b in pairs)
        print(f"{x} against {y}: {won} won, {lost} lost, {len(pairs) - won - lost - marked} tied, {marked} ahead of a run stopped early" + (f"; list price {sum(a['cost'].get('usd', 0) for a, _ in pairs):.2f} against {sum(b['cost'].get('usd', 0) for _, b in pairs):.2f} USD" if y == "A" else ""))
    (OUT / "table.json").write_text(json.dumps([dict(task=t, seed=k, arm=n, **r) for (t, k, n), r in rows.items()], indent=1))


def blind():
    out, key = OUT / "blind", {}
    for g in sorted(p for p in (OUT / "runs").iterdir() if all((p / n / "done.json").exists() for n in ARMS)):
        task, names = g.name.rpartition("-s")[0], random.SystemRandom().sample("XYZ", 3)
        if (out / g.name).exists():
            continue   # a second draw would make the first ranking worthless
        spec = json.loads((OUT / "tasks" / task / "spec.json").read_text())
        spec["scope"]["place_bbox"] = json.loads((g / "spec.json").read_text())["scope"]["place_bbox"]   # the same crop for all three
        for n, x in zip(ARMS, names):
            (out / g.name / x).mkdir(parents=True)
            critic.pictures(g / n / "best", spec, drc(board_file(g / n / "best")), out / g.name / x)
            key[f"{g.name}/{x}"] = n
    old = json.loads((out / "key.json").read_text()) if (out / "key.json").exists() else {}
    out.mkdir(parents=True, exist_ok=True)
    (out / "key.json").write_text(json.dumps({**old, **key}, indent=1))


def smoke(turns):
    folder, f = look("camera-block")
    spec, out = json.loads((ROOT / "runs/c5m/tasks/model/camera-block/spec.json").read_text()), OUT / f"smoke-{time.strftime('%m%d-%H%M')}"
    refuse_private(direct.brief(f, spec))
    first = frontier().calls()
    print(json.dumps(run_direct(folder, f, spec, out, None, turns, 900, task="camera-block", arm="smoke")))
    gate([r for l in (OUT / "calls.jsonl").read_text().splitlines() if (r := json.loads(l))["type"] == "reply" and r["n"] > first], turns)


def tokens(r):
    """(new input and cache writes, cache reads, output) of a reply, and their list price. Writes stay an hour, at twice the input price; checked on the Phase 1 calls."""
    u = r["usage"]
    new, read, out = u["input_tokens"] + u["cache_creation_input_tokens"], u["cache_read_input_tokens"], u["output_tokens"]
    return (new, read, out), (u["input_tokens"] * PRICE["input"] + u["cache_creation_input_tokens"] * 2 * PRICE["input"] + read * PRICE["read"] + out * PRICE["output"]) / 1e6


def gate(rows, turns):
    """What must hold before the 18 runs start; exits if anything does not."""
    if len(rows) != turns or any(r["error"] for r in rows):
        raise SystemExit(f"FAIL {len(rows)} of {turns} turns answered: {[r['error'] for r in rows]}")
    for r in rows:
        print(f"  call {r['n']}: new, read, output {tokens(r)[0]}; reported {r['list_price_usd']}, by its tokens {tokens(r)[1]:.4f}, session {r['session_usd']}")
    counts = [tokens(r)[0] for r in rows]
    start, turn, out = counts[0][0] + counts[0][1], sum(c[0] for c in counts[1:]) / max(len(counts) - 1, 1), sum(c[2] for c in counts) / len(counts)
    n = direct.TURNS
    run = ((start + (n - 1) * turn) * 2 * PRICE["input"] + sum(start + k * turn for k in range(n - 1)) * PRICE["read"] + n * out * PRICE["output"]) / 1e6
    total = 6 * run + 24 * .15 + 24 * .12 + sum(r["list_price_usd"] or 0 for r in rows)   # with every try of the specs and the critic used
    print(f"  one run of arm A: about {run:.2f} USD; everything: at most about {total:.2f} USD")
    checks = {"the cache is read from turn 2 on": all(c[1] > 0 for c in counts[1:]),
              "each price is the turn's own": all(r["list_price_usd"] and abs(r["list_price_usd"] - tokens(r)[1]) < .1 * tokens(r)[1] for r in rows), "within the caps": total < USD and rows[-1]["n"] + 6 * (n + 1 + ROUNDS) <= CALLS}
    print(*(f"  {'OK  ' if ok else 'FAIL'} {what}" for what, ok in checks.items()), sep="\n")
    if not all(checks.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=("check", "smoke", "group", "arm", "table", "blind"))
    p.add_argument("task", nargs="?", choices=FRESH)
    p.add_argument("arm", nargs="?", choices=ARMS)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--turns", type=int, default=5)
    a = p.parse_args()
    if a.what in ("group", "arm") and not a.task or a.what == "arm" and not a.arm:
        p.error("which task and arm?")
    {"check": check, "table": table, "blind": blind, "smoke": lambda: smoke(a.turns), "group": lambda: group(a.task, a.seed), "arm": lambda: arm(a.task, a.arm, a.seed)}[a.what]()
