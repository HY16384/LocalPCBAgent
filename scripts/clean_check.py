"""Does the cleanliness score prefer the cleaner of two placements? Pairs from the development boards: the designer's placement against
  a fault       parts out of line, two parts swapped so that connections cross, or a group scattered; legal, whatever its length
  a tradeoff    the same kinds of fault, but with connections 0.5 to 3 mm SHORTER than the designer's
  the Mover     boards that rule really produced (runs/m2/local). Here "the designer is cleaner" is an assumption, so it is reported apart

    clean_check.py          the weights in pcb_agent/clean.py on every pair
    clean_check.py --fit    try a grid of weights on the tuning boards first, then show the others, which had no say
"""
import itertools, json, math, multiprocessing, random, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from m2_vision import BOARDS, Place, legal, moved, rows
from pcb_agent import clean
from pcb_agent.board import Board
from pcb_agent.project import board_file
TUNE, EACH = ["battery-charger", "interface", "vl53l9cx"], 8
MOVER = {"charger-near": "battery-charger", "interface-near": "interface", "interface-far": "interface", "camera-far": "vl53l9cx"}
SAVED = ROOT / "runs/step-b/pairs.json"   # making the pairs takes minutes; delete it to make them again
KEYS = ["length", *clean.WEIGHTS]


def vector(b, refs):
    return [clean.ideal(b, refs), *clean.terms(b, refs).values()]


def fault(at, rng, kind, lined):
    seed = rng.choice(at.small)
    near = sorted((r for r in at.small if at.side(r) == at.side(seed) and math.dist(at.b.poses[r][:2], at.b.poses[seed][:2]) < 8), key=lambda r: math.dist(at.b.poses[r][:2], at.b.poses[seed][:2]))[:6]
    if kind == "out of line":
        near, axis = rng.choice(lined)
        by = [rng.uniform(-.9, .9) for _ in near]
        if max(abs(u - v) for u, v in zip(by, by[1:])) < .4:   # moved almost together: still in line
            return None
        return near, {r: (d, 0, 0) if axis == 0 else (0, d, 0) for r, d in zip(near, by)}
    if len(near) < 3:
        return None
    if kind == "swapped":
        r, s = rng.sample(near, 2)
        (x, y, a, _), (u, v, t, _) = at.b.poses[r], at.b.poses[s]
        return (near, {r: (u - x, v - y, t - a), s: (x - u, y - v, a - t)}) if at.b.kinds[r] == at.b.kinds[s] else None
    return near, {r: (rng.uniform(-1.6, 1.6), rng.uniform(-1.6, 1.6), rng.choice((0, 0, 90))) for r in near}


def pairs(name):
    at, out = Place(Board(board_file(ROOT / "runs/m0/src" / name))), []
    for kind, trade in itertools.product(("out of line", "swapped", "scattered"), (False, True)):
        rng, lined, got = random.Random(f"{name} {kind} {trade}"), list(rows(at, 3)), 0
        if kind == "out of line" and not lined or kind == "swapped" and trade:   # a swap that tangles is never shorter
            continue
        for _ in range(12000 if trade else 4000):
            if got == EACH:
                break
            if not (f := fault(at, rng, kind, lined)):
                continue
            near, change = f
            new = Place(moved(at.b, change))
            d = clean.ideal(new.b, near) - clean.ideal(at.b, near)
            if trade and not -3 < d < -.5 or not legal(new, change):
                continue
            if kind == "swapped" and clean.terms(new.b, near)["crossings"] <= clean.terms(at.b, near)["crossings"]:   # tangles nothing: no fault
                continue
            got += 1
            out.append((name, ("tradeoff: " if trade else "fault: ") + kind, near, change))
    return out


def measure(rows):
    """(board, kind, the designer's terms, the other's) for saved pairs."""
    boards, out = {}, []
    for name, kind, near, change in rows:
        b = boards.setdefault(name, None) or boards.__setitem__(name, Board(board_file(ROOT / "runs/m0/src" / name))) or boards[name]
        out.append((name, kind, vector(b, near), vector(moved(b, change), near)))
    return out


def mover_pairs():
    for task, name in MOVER.items():
        refs = json.loads((ROOT / "runs/m2/tasks" / task / "spec.json").read_text())["scope"]["allowed_refs"]
        designer = vector(Board(board_file(ROOT / "runs/m0/src" / name)), refs)
        seen = []
        for run in sorted((ROOT / "runs/m2/local").glob(f"*mover*/{task}/best")):
            if (got := vector(Board(board_file(run)), refs)) not in seen:   # several runs ended on the same placement
                seen.append(got)
                yield name, f"mover: {task}", designer, got


def report(found, w):
    wins = lambda rows: sum(sum(k * (z - a) for k, a, z in zip((1, *w), p, q)) > 0 for _, _, p, q in rows)
    for kind in dict.fromkeys(k for _, k, _, _ in found):
        cells = []
        for group in ([n for n in BOARDS if n in TUNE], [n for n in BOARDS if n not in TUNE]):
            rows = [r for r in found if r[1] == kind and r[0] in group]
            cells.append(f"{wins(rows):3}/{len(rows):<3}" if rows else "   -   ")
        print(f"  {kind:24} tuning boards {cells[0]}  other boards {cells[1]}")
    return wins


def main():
    began = time.monotonic()
    with multiprocessing.Pool(5) as pool:
        if not SAVED.exists():
            SAVED.parent.mkdir(parents=True, exist_ok=True)
            SAVED.write_text(json.dumps([p for ps in pool.map(pairs, BOARDS) for p in ps]))
        saved = json.loads(SAVED.read_text())
        made = [p for ps in pool.map(measure, [[r for r in saved if r[0] == n] for n in BOARDS]) for p in ps]
    real = list(mover_pairs())
    print(f"{len(made)} made pairs, {len(real)} against the Mover, {time.monotonic() - began:.0f} s")
    if "--fit" in sys.argv:
        tune = [p for p in made if p[0] in TUNE]
        share = lambda w: sum(sum(k * (z - a) for k, a, z in zip((1, *w), p, q)) > 0 for _, _, p, q in tune) / len(tune)
        print("tuning boards only, stray_mm = 1; columns: crossings 0, 1, 2, 4, 8")
        for line in (0, .5, 1, 1.5, 2, 2.5, 3, 4, 5, 8):   # take the smallest that is enough: a larger weight overrules length more than it must
            print(f"  out_of_line {line:3}  " + "  ".join(f"{share((cross, line, 1)):4.0%}" for cross in (0, 1, 2, 4, 8)))
    print("weights in clean.py", tuple(clean.WEIGHTS.values()))
    report(made + real, tuple(clean.WEIGHTS.values()))
    if "--failed" in sys.argv:   # tuning boards only: looking at the others would tune on them
        for (name, kind, near, change), (_, _, a, z) in zip([s for n in BOARDS for s in saved if s[0] == n], made):
            if name in TUNE and sum(k * (v - u) for k, u, v in zip((1, *clean.WEIGHTS.values()), a, z)) <= 0:
                print(f"  {name:16}{kind:24}{[round(v - u, 2) for u, v in zip(a, z)]} {({r: [round(x, 1) for x in c] for r, c in change.items()})}")
    for name, kind, a, z in real:
        print(f"  {kind:24} designer {[round(v, 1) for v in a]}  Mover {[round(v, 1) for v in z]}   {KEYS}")


if __name__ == "__main__":
    main()
