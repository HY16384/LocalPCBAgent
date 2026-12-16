"""Does the focused picture tell a model anything the text doesn't? Questions with one right answer, marked by code.

    m2_vision.py MODEL...      ask them
    m2_vision.py --samples DIR  write a few of the questions and pictures to check by hand
"""
import base64, collections, io, json, math, random, re, subprocess, sys, tempfile, time, urllib.request
from pathlib import Path
from PIL import Image
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from pcb_agent.board import Board, Pad, outline, pad_to_track, point_to_track
from pcb_agent.model import state
from pcb_agent.project import board_file
from pcb_agent.render import corners, spanning
from pcb_agent.spec import Scope, Spec
from pcb_agent.tools import Tools
COUNT, GAP = 20, 1.5
BOARDS = ["tof", "battery-charger", "interface", "vl53l9cx", "fpga"]   # development boards only
TMP = Path(tempfile.mkdtemp())


def draw(pcb, **options):
    out = TMP / "q.png"
    p = subprocess.run([sys.executable, "-m", "pcb_agent.render", str(pcb), str(out), json.dumps(options)], capture_output=True, text=True, cwd=ROOT)
    if p.returncode:
        raise RuntimeError(p.stderr[-300:])
    return out.read_bytes(), p.stdout.strip()


def text_of(tools, net):
    """The lines an agent gets today for this net and part."""
    f, row = tools.describe_net(net), dict(net=net, length_mm=tools.board.length(net), vias=tools.board.vias(net), ideal_mm=0, excess_mm=9, open=False, in_the_way=tools.blockers(net))
    return state(dict(score=[0], best=[0], edits_left=6, problems=[], constraint_violations=[], suspects=[row], parts=tools.describe_parts(), focus=[f]))


def blocker_questions(b, pcb, rng):
    """Which of three coloured nets crosses the dashed line?"""
    signal = [n for n in b.pads if n not in b.zone_nets and 2 <= len(b.pads[n]) <= 4 and b.length(n)]
    rng.shuffle(signal)
    for net in signal:
        legs = [(p[3:5], q[3:5]) for p, q in spanning(b.pads[net])]
        if not 3 < sum(math.dist(*l) for l in legs) < 20:
            continue
        line = [(a[0] + (z[0] - a[0]) * i / 80, a[1] + (z[1] - a[1]) * i / 80) for a, z in legs for i in range(81)]
        near = collections.defaultdict(lambda: 99)
        for c in b.copper:
            if c.net != net and c.net not in b.zone_nets and c.kind != "via":
                near[c.net] = min(near[c.net], min(point_to_track(q, c) for q in line))
        for n in near:
            near[n] = min(near[n], min((math.dist(q, p[3:5]) - max(p.w, p.h) / 2 for p in b.pads[n] for q in line), default=99))
        crosses, clear = [n for n, d in near.items() if d < .02], [n for n, d in near.items() if .6 < d < 2]
        if crosses and len(clear) >= 2:
            nets = [rng.choice(crosses), *rng.sample(clear, 2)]
            right = nets[0]
            rng.shuffle(nets)
            yield dict(pcb=pcb, options=dict(target=net, blockers=nets), answer="ABC"[nets.index(right)], choices="ABC",
                       ask="Which coloured net crosses the dashed white line: A, B or C?")


def hull(b, ref):
    q = [c for ps in [*b.pads.values(), b.loose] for p in ps if p.ref == ref for c in corners(p)]
    x0, y0, x1, y1 = min(x for x, _ in q), min(y for _, y in q), max(x for x, _ in q), max(y for _, y in q)
    return x0, y0, x1, y1


def small_parts(b, rng):
    refs = sorted(r for r in b.poses if re.fullmatch(r"(R|C|L|FB)\d+", r or "") and b.nets_of(r) - b.zone_nets and sum(p.ref == r for ps in b.pads.values() for p in ps) == 2)
    rng.shuffle(refs)
    for r in refs:
        net = min((n for n in b.nets_of(r) - b.zone_nets), key=lambda n: len(b.pads[n]))
        if 2 <= len(b.pads[net]) <= 6:
            yield r, net


def space_questions(b, pcb, rng):
    """On which side of the part is there free space?"""
    edge = [b.copper[0]._replace(points=(u, v), mid=None) for way in outline(b) for u, v in zip(way, way[1:])]
    for ref, net in small_parts(b, rng):
        x0, y0, x1, y1 = hull(b, ref)
        layer = next(p for p in b.pads[net] if p.ref == ref).layers[0]
        own, touched, blocked = b.nets_of(ref), set(), set()   # a side with only the part's own tracks is neither free nor clearly blocked
        for side, (a, c, e, f) in dict(N=(x0, y0 - GAP, x1, y0 - .1), S=(x0, y1 + .1, x1, y1 + GAP), W=(x0 - GAP, y0, x0 - .1, y1), E=(x1 + .1, y0, x1 + GAP, y1)).items():
            zone = Pad("", "", "", (a + e) / 2, (c + f) / 2, e - a, f - c, 0, [])
            hits = {t.net for t in b.copper if (t.kind == "via" or t.layer == layer) and pad_to_track(zone, t) < t.size / 2}
            for p in (p for ps in [*b.pads.values(), b.loose] for p in ps if p.ref != ref and (layer in p.layers or "*.Cu" in p.layers)):
                k = corners(p)
                if any(pad_to_track(zone, b.copper[0]._replace(points=uv)) == 0 for uv in zip(k, k[1:] + k[:1])) or (abs(zone.x - p.x) < zone.w / 2 and abs(zone.y - p.y) < zone.h / 2):
                    hits.add("pad")
            if any(pad_to_track(zone, t) == 0 for t in edge):
                hits.add("edge")
            if hits:
                touched.add(side)
            if hits - own:
                blocked.add(side)
        free = [s for s in "NESW" if s not in touched]
        if len(free) == 1 and len(blocked) == 3:
            yield dict(pcb=pcb, ref=ref, net=net, answer=free[0], choices="NESW",
                       options=dict(target=net, parts=[ref], layers=[layer], bbox=[(x0 + x1) / 2 - 5, (y0 + y1) / 2 - 5, (x0 + x1) / 2 + 5, (y0 + y1) / 2 + 5]),
                       ask=f"Look at part {ref} (yellow box 1) on layer {layer}. On exactly one side there is at least {GAP} mm inside the board with no pad, track or via next to it. "
                           "Which side: N (up, smaller y), S (down), E (right) or W (left)?")


def place_questions(b, pcb, rng):
    """Where is the part? Needed to turn what it sees into place_at."""
    for ref, net in small_parts(b, rng):
        x0, y0, x1, y1 = hull(b, ref)
        dx, dy = rng.uniform(-3, 3), rng.uniform(-3, 3)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        yield dict(pcb=pcb, ref=ref, net=net, answer=(round(cx, 2), round(cy, 2)), choices=None, options=dict(target=net, parts=[ref], bbox=[cx + dx - 5, cy + dy - 5, cx + dx + 5, cy + dy + 5]),
                   ask="What are the coordinates in mm of the centre of yellow box 1? Read them from the grid and the numbers on the edges. Answer as \"x, y\".")


def questions():
    out = {}
    for kind, make in (("blocker", blocker_questions), ("free side", space_questions), ("position", place_questions)):
        rng, got, sources = random.Random(1), [], []
        for name in BOARDS:
            pcb = board_file(ROOT / "runs/m0/src" / name)
            sources.append(make(Board(pcb), pcb, rng))
        while sources and len(got) < COUNT:   # one from each board in turn
            for s in list(sources):
                full = lambda q: q["choices"] and sum(g["answer"] == q["answer"] for g in got) >= math.ceil(COUNT / len(q["choices"]))
                while (q := next(s, None)) and full(q):   # every answer equally often, so always giving the same one earns nothing
                    pass
                if q is None:
                    sources.remove(s)
                elif len(got) < COUNT:
                    got.append(q)
        out[kind] = got
    return out


def ask(model, parts, limit=80):
    body = dict(model=model, messages=[{"role": "user", "content": parts}], reasoning_effort="none", max_tokens=limit, temperature=0)
    t = time.monotonic()
    req = urllib.request.Request("http://localhost:11434/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=300) as r:
        d = json.load(r)
    return d["choices"][0]["message"]["content"] or "", time.monotonic() - t, d["usage"]["prompt_tokens"]


def correct(q, reply):
    said = (re.findall(r'"answer"\s*:\s*"?([^"}]*)', reply) or [reply])[-1]
    if q["choices"]:
        return said.strip().upper()[:1] == q["answer"]
    n = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", said)][:2]
    return len(n) == 2 and math.dist(n, q["answer"]) <= 1


image = lambda png: {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()}}
if __name__ == "__main__":
    every = questions()
    print({k: (len(v), dict(collections.Counter(q["answer"] for q in v)) if v and v[0]["choices"] else "") for k, v in every.items()}, flush=True)
    if sys.argv[1] == "--samples":
        for kind, qs in every.items():
            for i, q in enumerate(qs[:4]):
                png, legend = draw(q["pcb"], **q["options"])
                (Path(sys.argv[2]) / f"{kind.replace(' ', '-')}-{i}.png").write_bytes(png)
                print(kind, i, q["ask"], "->", q["answer"], "|", legend.replace("\n", " / "))
        sys.exit()
    for name in sys.argv[1:]:
        print("\n==", name, flush=True)
        ask(name, [{"type": "text", "text": "Say ok."}])
        png, _ = draw(every["blocker"][0]["pcb"], **every["blocker"][0]["options"])
        for size in (448, 896, 1344, 1792):
            buf = io.BytesIO()
            Image.open(io.BytesIO(png)).resize((size, size)).save(buf, "PNG")
            print(f"  {size} px picture: {ask(name, [{'type': 'text', 'text': 'Say ok.'}, image(buf.getvalue())], 5)[2]} prompt tokens", flush=True)
        for kind, qs in every.items():
            for mode in (("picture", "text", "both") if kind == "free side" else ("picture",)):   # the text already states the other two answers
                right, secs, tokens, said = 0, 0, 0, collections.Counter()
                for q in qs:
                    png, legend = draw(q["pcb"], **q["options"])
                    content = []
                    if mode != "text":
                        content += [image(png), {"type": "text", "text": legend}]
                    if mode != "picture":
                        content.append({"type": "text", "text": text_of(Tools(Path(q["pcb"]).parent, Spec(Scope(allowed_refs=[q["ref"]]))), q["net"])})
                    content.append({"type": "text", "text": q["ask"] + '\nReply with JSON only: {"answer": "..."}'})
                    reply, s, n = ask(name, content)
                    ok = correct(q, reply)
                    right, secs, tokens = right + ok, secs + s, tokens + n
                    said[(re.findall(r'"answer"\s*:\s*"?([^"}]*)', reply) or ["?"])[-1][:1] if q["choices"] else ok] += 1
                guess = {"blocker": "33%", "free side": "25%", "position": "about 3%"}[kind]
                print(f"  {kind:10} {mode:8} {right:2}/{len(qs)} right (guessing: {guess})  {secs / len(qs):.1f} s, {tokens // len(qs)} tokens each  answers {dict(said)}", flush=True)
        subprocess.run(["ollama", "stop", name], capture_output=True)
