"""Gate 1: do specs written by a frontier model beat those of a rule without one? Both get the same facts (pcb_agent/manager.py) about the same start boards.

    c5_gate.py facts TASK                     what the model reads; free
    c5_gate.py rule                           the rule's specs; free
    c5_gate.py ask [TASK...] --max-calls 20   --samples answers per task through `claude -p`, on your Claude login. The ledger, runs/c5m/calls.jsonl, counts all earlier calls too
    c5_gate.py table                          every spec against the hand-written one
    c5_gate.py tasks                          engine tasks for b3_arms.py, one folder per arm; the model's arm is always its first answer that passed, sample 0 first
    c5_gate.py run [TASK...] --seeds 2         the engine on every arm, --seconds each, one after another; goes on where it stopped
    c5_gate.py score [TASK...] --seeds 2       finished engine runs, all scored by the hand-written spec, whatever spec they ran with, and each by its own rules
The boards had the hand-picked parts scattered, so in the engine every arm moves exactly those; the choice of parts is only compared in `table`.
"""
import argparse, collections, json, shutil, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from b2_blocks import BLOCKS, HELD, VARIANTS
from pcb_agent import clean, manager
from pcb_agent.board import Board
from pcb_agent.evaluate import VIA_COST_MM, drc, score
from pcb_agent.project import board_file, copy_project
from pcb_agent.spec import Spec

OUT, ARMS = ROOT / "runs/c5m", ("hand", "rule", "model")
TASKS = {"tof-block": ("runs/b2/tasks/tof-block", BLOCKS["tof-block"][1]), "monitor-block": ("runs/b2/tasks/monitor-block", BLOCKS["monitor-block"][1]),
         "camera-block": ("runs/b2/tasks/camera-block", BLOCKS["camera-block"][1]), "acoustic-power-c5": ("runs/c4/tasks/acoustic-power-c5", HELD["acoustic-power"][1])}
# What each capacitor serves, checked by the user and against the pin names in the schematics: the pin nearest in the designer's layout can be an enable
# or a mode pin strapped to the supply. These replace the owners in a task's spec file, whose runs/c4 copy still has C202 on such a pin.
# monitor's C8 and C9 filter signals, so they have no supply pin. camera's C9 and C10 serve the sensor U1, which stays: only the hand arm knows
# their owners, because the rule and the model rightly leave them out of the block, so `score` lists every capacitor's distance.
OWNERS = {"tof-block": {"C1": "U1.C4", "C3": "U2.16", "C5": "U1.B7", "C6": "U1.A3", "C7": "U2.15"},
          "monitor-block": {"C23": "U2.8"},
          "camera-block": {"C1": "U2.2", "C2": "U2.6", "C3": "U2.4", "C4": "U3.7", "C5": "Y1.4", "C9": "U1.E8", "C10": "U1.C12"},
          "acoustic-power-c5": VARIANTS["acoustic-power-c5"][3]}


def hand(task):
    """The hand-written spec in the form of an answer."""
    s = json.loads((ROOT / TASKS[task][0] / "spec.json").read_text())
    hard = s["hard_constraints"]
    return dict(allowed_refs=s["scope"]["allowed_refs"], decouple=[dict(part=r, serves=o) for r, o in OWNERS[task].items()], route_first=s.get("route_first", []),
                **{k: hard.get(k, []) for k in ("net_width", "no_width_rule", "diff_pair", "no_pair_rule", "apart")})


def answers(task):
    """{name: record} of what `rule` and `ask` saved."""
    return {p.stem: json.loads(p.read_text()) for p in sorted((OUT / "answers" / task).glob("[!.]*.json"))}


def save(task, name, **record):
    p = OUT / "answers" / task / f"{name}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(record, indent=1))


def look(task):
    folder, seeds = TASKS[task]
    return ROOT / folder / "board", manager.facts(ROOT / folder / "board", seeds)


def ask(tasks, samples, model, max_calls):
    m = manager.Frontier(OUT / "calls.jsonl", max_calls, model)
    for k in range(samples):   # one round over all tasks at a time, so that a task with many corrections cannot use up the others' calls
        for task in tasks:
            name = f"{model}-{k}"
            if name in answers(task):
                print(f"{task} {name}: already there", flush=True)
                continue
            board, f = look(task)
            answer, spec, tries = m.spec(board, f, task=task, sample=k)
            save(task, name, answer=answer, spec=spec, tries=tries)
            print(f"{task} {name}: {'passed' if spec else 'FAILED'} after {len(tries)}, {m.calls()} calls in all", flush=True)


def table():
    for task in TASKS:
        want = hand(task)
        owners = {d["part"]: d["serves"] for d in want["decouple"]}
        ruled = lambda a: {n: r["min_width_mm"] for r in a["net_width"] for n in r["nets"]}
        print(f"{task}: {len(want['allowed_refs'])} parts, owners {owners}, widths {ruled(want)}")
        for name, rec in answers(task).items():
            if not (a := rec["answer"]):
                print(f"  {name}: no answer passed: {[t['error'] for t in rec['tries']]}")
                continue
            got, a_owners, w = {*a["allowed_refs"]}, {d["part"]: d["serves"] for d in a["decouple"]}, ruled(a)
            ic = lambda o: o.partition(".")[0]
            print(f"  {name}: tries {len(rec['tries'])}, missing {sorted({*want['allowed_refs']} - got)}, extra {sorted(got - {*want['allowed_refs']})}\n"
                  f"     owners: same IC {sum(ic(a_owners.get(r, '')) == ic(o) for r, o in owners.items())}/{len(owners)}, differ {({r: a_owners.get(r) for r, o in owners.items() if a_owners.get(r) != o})}, "
                  f"more {({r: o for r, o in a_owners.items() if r not in owners})}\n"
                  f"     widths {w}, pairs {len(a['diff_pair'])}, apart {[(r['a'], r['b'], r['mm']) for r in a['apart']]}, first {a['route_first']}")


def tasks():
    for task in TASKS:
        board, f = look(task)
        found = answers(task)
        model = next((r["answer"] for n, r in found.items() if n != "rule" and r["answer"]), None)
        for arm, answer in zip(ARMS, (hand(task), found.get("rule", {}).get("answer"), model)):
            if not answer:
                print(f"{task} {arm}: no answer yet")
                continue
            out = OUT / "tasks" / arm / task
            copy_project(board, out / "board")
            (out / "spec.json").write_text(json.dumps(manager.build(answer, board, f, hand(task)["allowed_refs"]), indent=1))
            shutil.copy2(ROOT / TASKS[task][0] / "reference.json", out / "reference.json")
            print(f"{task} {arm}: ready")


def best(arm, seed, task):
    return OUT / f"runs/seed{seed}" / arm / "search" / task


def run(tasks, seeds, seconds):
    """The engine on every arm, one run at a time, because they share the clock. Finished runs are kept, so a stopped series can go on."""
    for seed in range(seeds):
        for task in tasks:
            for arm in ARMS:
                out = best(arm, seed, task)
                if (out / "best").exists():
                    print(f"{task} {arm} seed {seed}: already there", flush=True)
                    continue
                if out.exists():
                    raise SystemExit(f"{out} holds an unfinished run: look at it, then move it away")
                p = subprocess.run([sys.executable, ROOT / "scripts/b3_arms.py", "run", task, "search", "--seconds", str(seconds), "--seed", str(seed),
                                    "--tasks", OUT / "tasks" / arm, "--runs", OUT / f"runs/seed{seed}" / arm], capture_output=True, text=True)
                print(f"{task} {arm} seed {seed}: " + (p.stdout.strip() or "no result") + (f" FAILED {p.stderr[-800:]}" if p.returncode else ""), flush=True)


def scores(tasks, seeds):
    """Every board by the hand spec, the shared rubric; then what no rubric shows: the rules of each arm's spec the board breaks, its own among them,
    each capacitor's distance to its owner, and the widths and gaps the model asked for."""
    for task in tasks:
        specs = {arm: Spec.load(p) for arm in ARMS if (p := OUT / "tasks" / arm / task / "spec.json").exists()}
        rubric, ref, pcb = specs["hand"], json.loads((ROOT / TASKS[task][0] / "reference.json").read_text()), board_file(ROOT / TASKS[task][0] / "board")
        base = VARIANTS[task][0] if task in VARIANTS else task
        rows = {"designer": board_file(ROOT / ("runs/heldout" if base in HELD else "runs/m0/src") / {**BLOCKS, **HELD}[base][0]), "start": pcb}
        rows.update({f"{arm} s{k}": board_file(best(arm, k, task) / "best") for arm in ARMS for k in range(seeds) if (best(arm, k, task) / "best").exists()})
        with ThreadPoolExecutor(4) as pool:
            found = dict(zip(rows, pool.map(drc, rows.values())))
        print(f"{task} (errors added, open, errors, rules broken, cost) by the hand spec; the designer's block nets are {ref['routing_mm']} mm")
        wanted = specs.get("model", rubric)
        for name, p in rows.items():
            b, (arm, _, k) = Board(p), name.partition(" s")
            pads = collections.defaultdict(list)
            for q in (q for ps in b.pads.values() for q in ps):
                pads[q.ref].append(q)
            caps = {r: round(clean._stray(b, pads[r], pads, o), 1) for r, o in rubric.decouple.items()}
            print(f"  {name:9} {score(b, found[name], rubric, found['start'])}  block nets {sum(b.length(n) + VIA_COST_MM * b.vias(n) for n in ref['nets']):.1f} mm  {clean.terms(b, rubric.scope.allowed_refs, rubric.decouple)}\n"
                  f"            capacitors to owner, mm: {caps}\n"
                  f"            rules broken, by whose spec: {({a: len(s.violations(b)) for a, s in specs.items()})}; narrow width: {({n: w[2] for r in wanted.net_width for n in r.nets if (w := b.widths(n))})}; "
                  f"gaps: {({f'{r.a} / {r.b}': round(r.gap(b)[0], 2) for r in wanted.apart})}")
            if arm in specs:
                print("".join(f"            breaks its own: {why}\n" for _, why in specs[arm].violations(b)), end="")
                log = [json.loads(l) for l in (best(arm, int(k), task) / "log.jsonl").read_text().splitlines()]
                laid = [r["result"] for r in log if r["type"] == "edit" and r["tool"] == "place_layout"]
                print(f"            layouts tried {len(laid)}, refused {sum(not r['ok'] for r in laid)} {sorted({r['reason'][:90] for r in laid if not r['ok']})}")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", choices=("facts", "rule", "ask", "table", "tasks", "run", "score"))
    p.add_argument("task", nargs="*", metavar="TASK", help=", ".join(TASKS))
    p.add_argument("--samples", type=int, default=3)
    p.add_argument("--seeds", type=int, default=2)
    p.add_argument("--seconds", type=float, default=900)
    p.add_argument("--model", default=manager.MODEL)
    p.add_argument("--max-calls", type=int, default=20, help="for ask: the most calls the ledger may ever hold")
    a = p.parse_args()
    if bad := [t for t in a.task if t not in TASKS]:
        p.error(f"unknown tasks {bad}")
    if a.what == "facts":
        for t in a.task or TASKS:
            print(manager.text(look(t)[1]), "\n")
    elif a.what == "rule":
        for t in a.task or TASKS:
            board, f = look(t)
            answer = manager.rule(f)
            save(t, "rule", answer=answer, spec=manager.build(answer, board, f), tries=[{}])
    elif a.what == "ask":
        ask(a.task or list(TASKS), a.samples, a.model, a.max_calls)
    elif a.what == "run":
        run(a.task or list(TASKS), a.seeds, a.seconds)
    elif a.what == "score":
        scores(a.task or list(TASKS), a.seeds)
    else:
        dict(table=table, tasks=tasks)[a.what]()
