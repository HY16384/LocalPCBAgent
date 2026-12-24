"""Phase 4, step 2: does the reviewer (pcb_agent/reviewer.py) see what the user saw? The 8 finished boards of Phase 3 step 4, one request each, answer key: runs/p4/blind/ranking.txt.

    p5_review.py show      free: writes the 8 requests to runs/p5/review and checks them for anything private
    p5_review.py ask       sends them, three at a time: needs the user's permission. Boards that have an answer are skipped
    p5_review.py table     the verdicts against the key
    p5_review.py pairs     the comparison of two boards, which decides whether a fix is kept: the three pairs with equal faults, each in both orders, out of the same budget.
                           Written down before it ran: it is good enough if it picks the user's board at least 5 times of 6, and never the other one in both orders
"""
import json, sys
from concurrent.futures import ThreadPoolExecutor
import p3_arms
from p2_arms import ROOT
from pcb_agent import manager, pipeline, reviewer
from pcb_agent.evaluate import drc
from pcb_agent.project import board_file

OUT, CALLS, USD = ROOT / "runs/p5/review", 16, 2
BOARDS = [(t, k, a) for t in ("protector", "nrf-core") for k in (0, 1) for a in ("routing", "engine")]   # routing is the board the user chose, all four times
# What the user's notes say is wrong with the other board, written down before any request: an issue that names one of these parts or nets has found it.
KEY = {("protector", 0): {"R15", "C21", "Net-(U4-VC3)", "/Battery_holder/BAT_TH"}, ("protector", 1): {"R23", "R51", "R14", "Net-(U4-CCFG)", "/Battery_holder/AVDD"},
       ("nrf-core", 0): {"C19", "Net-(U5-DEC1)", "C15", "R8", "/Debugger/TRG_~{RESET}_NRF52"}, ("nrf-core", 1): {"Net-(U5-XC1)", "C10", "C17", "C15", "R8"}}
name = lambda t, k, a: f"{t}-s{k}-{a}"


class Shown(Exception):
    pass


def look(board, frontier):
    t, k, a = board
    start, f = p3_arms.look(t)
    folder, spec, first = p3_arms.place(t, k, a) / "best", p3_arms.spec(t, k), drc(board_file(start))
    d = drc(board_file(folder))
    found = reviewer.faults(folder, spec, start, first, d)
    return found, reviewer.review(frontier, folder, spec, f, found, first, d, board=name(*board))


def show(board):
    def keep(cmd, input, **_):
        blocks = json.loads(input)["message"]["content"]
        (OUT / f"{name(*board)}.txt").write_text(cmd[cmd.index("--system-prompt") + 1] + "\n\n---\n\n" + "\n".join(b.get("text", "[picture]") for b in blocks))
        raise Shown(sum(b["type"] == "image" for b in blocks), sum(len(b.get("text", "")) for b in blocks))
    try:
        look(board, manager.Frontier(OUT / f"none-{name(*board)}.jsonl", 9, run=keep, guard=pipeline.guard))
    except Shown as e:
        (OUT / f"none-{name(*board)}.jsonl").unlink()
        return f"{name(*board)}: {e.args[0]} pictures, {e.args[1]} characters, nothing private"


def ask(board):
    p = OUT / f"{name(*board)}.json"
    if not p.exists():
        found, r = look(board, manager.Frontier(OUT / "calls.jsonl", CALLS, max_usd=USD, guard=pipeline.guard))
        p.write_text(json.dumps(dict(tier1=found, tier2=r), indent=1))
    return f"{name(*board)}: {json.loads(p.read_text())['tier2']['verdict']}"


def pair(job):
    t, k, chosen = job   # the letter of the board the user chose
    p = OUT / f"pair-{t}-s{k}-{chosen}.json"
    if not p.exists():
        start, f = p3_arms.look(t)
        first, spec = drc(board_file(start)), p3_arms.spec(t, k)
        other, liked = (p3_arms.place(t, k, a) / "best" for a in ("engine", "routing"))
        both = {who: reviewer.faults(folder, spec, start, first) for who, folder in (("before", other), ("after", liked))}
        r = reviewer.compare(manager.Frontier(OUT / "calls.jsonl", CALLS, max_usd=USD, guard=pipeline.guard), other, liked, spec, f, first, both, draw=lambda: float(chosen == "X"), pair=f"{t}-s{k}-{chosen}")
        p.write_text(json.dumps(r, indent=1))
    r = json.loads(p.read_text())
    return f"{t} s{k}, the user's board is {chosen}: it says {r['said']}. {r['why']}"


def table():
    passed = caught = 0
    for t, k, a in BOARDS:
        r = json.loads((OUT / f"{name(t, k, a)}.json").read_text())
        one, two = reviewer.found(r["tier1"]), r["tier2"]
        hit = sorted({x for i in two["issues"] for x in (*i["parts"], *i["nets"])} & KEY[t, k])
        passed += a == "routing" and two["verdict"] == "pass"
        caught += a == "engine" and two["verdict"] == "fix" and bool(hit)
        print(f"{name(t, k, a):20} {'chosen' if a == 'routing' else 'beaten'}  tier 1: {'; '.join(one) or 'no faults'}\n   tier 2: {two['verdict']}" + (f", names {hit} of the key" if a == "engine" else "") + f"\n   {two['seen']}")
        for i in two["issues"]:
            print(f"   - {i['kind']} {i['parts']} {i['nets']}: {i['wrong']} -> {i['fix']}")
    rows = [json.loads(l) for l in (OUT / "calls.jsonl").read_text().splitlines()]
    print(f"passes {passed} of the 4 chosen boards, finds a flaw of the key on {caught} of the 4 beaten ones; {sum(r['type'] == 'call' for r in rows)} requests, {sum(r.get('list_price_usd') or 0 for r in rows):.2f} USD")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    if sys.argv[1] == "table":
        table()
    else:
        with ThreadPoolExecutor(3) as pool:
            jobs = [(t, k, x) for x, y in ("XY", "YX") for t, k, x in (("protector", 0, x), ("protector", 1, y), ("nrf-core", 0, x))] if sys.argv[1] == "pairs" else BOARDS
            for line in pool.map({"show": show, "ask": ask, "pairs": pair}[sys.argv[1]], jobs):
                print(line, flush=True)
