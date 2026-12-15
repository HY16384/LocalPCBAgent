"""Milestone 0 helpers: an independent board reader plus KRT and kicad-cli wrappers."""
import collections, json, math, os, re, shutil, signal, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KRT = ROOT / "third_party/KiCadRoutingTools"
CLI = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
SIBLINGS = (".kicad_pro", ".kicad_dru")
TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[()]|[^\s()]+')


def sexpr(text):
    stack = [[]]
    for m in TOKEN.finditer(text):
        t = m.group()
        if t == "(":
            stack.append([])
        elif t == ")":
            done = stack.pop(); stack[-1].append(done)
        else:
            stack[-1].append(re.sub(r"\\(.)", r"\1", t[1:-1]) if t[0] == '"' else t)
    assert len(stack) == 1, "unbalanced s-expression"
    return stack[0][0]


def kids(node, name):
    return [c for c in node if isinstance(c, list) and c and c[0] == name]


def val(node, name, default=None):
    k = kids(node, name)
    return k[0][1:] if k else default


def reference(footprint):
    """KiCad 8+ stores the reference as a property; older files use fp_text."""
    return next((p[2] for p in kids(footprint, "property") if p[1] == "Reference"),
                next((t[2] for t in kids(footprint, "fp_text") if t[1] == "reference"), None))


class Board:
    def __init__(self, path):
        self.path = Path(path)
        root = sexpr(self.path.read_text())
        names = {n[1]: n[2] for n in kids(root, "net") if len(n) > 2}
        # KiCad 10 stores net names; older files store net numbers.
        net = lambda n: (lambda v: names.get(v[-1], v[-1]) if v else "")(val(n, "net"))
        self.tracks = collections.Counter()   # (net, kind, geometry) -> count
        self.vias = collections.Counter()     # (net, x, y, size)
        self.length = collections.Counter()
        r = lambda xs: tuple(round(float(x), 4) for x in xs)
        for kind in ("segment", "arc"):
            for s in kids(root, kind):
                a, b = r(val(s, "start")), r(val(s, "end"))
                mid = r(val(s, "mid")) if kind == "arc" else None
                n = net(s)
                self.tracks[(n, tuple(sorted((a, b))), mid, val(s, "layer")[0], *r(val(s, "width")))] += 1
                self.length[n] += (math.dist(a, mid) + math.dist(mid, b)) if mid else math.dist(a, b)
        for v in kids(root, "via"):
            self.vias[(net(v), *r(val(v, "at")[:2]), *r(val(v, "size")))] += 1
        self.zone_nets, self.poses, self.pads = set(), {}, collections.defaultdict(list)
        for z in kids(root, "zone"):
            n = (val(z, "net_name") or [net(z)])[0]
            if n and not kids(z, "keepout"):
                self.zone_nets.add(n)
        for f in kids(root, "footprint"):
            ref = reference(f)
            at = [float(x) for x in val(f, "at")]; x, y, rot = (at + [0.0])[:3]
            self.poses[ref] = (x, y, rot, val(f, "layer")[0])
            c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
            for p in kids(f, "pad"):
                px, py = [float(q) for q in val(p, "at")[:2]]
                if net(p):
                    self.pads[net(p)].append((ref, p[1], round(x + px*c + py*s, 4), round(y - px*s + py*c, 4)))

    def copper(self):
        return self.tracks + collections.Counter({(*k, "via"): v for k, v in self.vias.items()})


def changed_nets(a, b):
    ca, cb = a.copper(), b.copper()
    return {k[0] for k in (ca - cb) + (cb - ca)}


def moved(a, b):
    return {r for r in a.poses | b.poses if a.poses.get(r) != b.poses.get(r)}


def copy_project(src, dst):
    shutil.rmtree(dst, ignore_errors=True); shutil.copytree(src, dst)
    return next(Path(dst).glob("*.kicad_pcb"))


def rules(pcb):
    """Parsed rule content, so harmless reformatting is not reported as a change."""
    out = {}
    for ext in SIBLINGS:
        p = Path(pcb).with_suffix(ext)
        if p.exists():
            out[ext] = json.loads(p.read_text()) if ext == ".kicad_pro" else p.read_text()
    return out


def diff_keys(a, b, prefix=""):
    if isinstance(a, dict) and isinstance(b, dict):
        return [d for k in sorted(a.keys() | b.keys()) for d in diff_keys(a.get(k), b.get(k), f"{prefix}/{k}")]
    return [] if a == b else [f"{prefix}: {str(a)[:60]} -> {str(b)[:60]}"]


SAFE_ENV = {"KICAD_RIP_PREEXISTING": "0", "KICAD_FINALIZE_RIP": "0"}


def krt(script, *args, safe=True, timeout=900):
    args = [str(a) for a in args]
    if safe and script.startswith("py_router/route"):
        args += ["--no-fix-drc-settings", "--escalation", "board", "--keep-input-copper"]
    t = time.time()
    p = subprocess.Popen([sys.executable, "-X", "utf8", str(KRT / script), *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, start_new_session=True, env={**os.environ, **(SAFE_ENV if safe else {})})
    try:
        out, _ = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)   # KRT starts child processes that would outlive it
        p.wait(); raise
    return p.returncode, time.time() - t, out


def restore_rules(src, out):
    """KRT writes its own notes into .kicad_pro. Put the original rule files back after every call."""
    for ext in SIBLINGS:
        p = Path(src).with_suffix(ext)
        if p.exists():
            shutil.copy(p, Path(out).with_suffix(ext))


def drc(pcb):
    out = Path(pcb).with_suffix(".drc.json")
    t = time.time()
    p = subprocess.run([CLI, "pcb", "drc", "--format", "json", "--severity-all", "--refill-zones", "-o", str(out), str(pcb)],
                       capture_output=True, text=True)
    if p.returncode or not out.exists():
        raise RuntimeError(p.stdout + p.stderr)
    d = json.loads(out.read_text()); d.pop("date", None)
    d["errors"] = collections.Counter(v["type"] for v in d["violations"] if v["severity"] == "error")
    d["open"], d["secs"] = len(d["unconnected_items"]), time.time() - t
    return d


def routing_cost(b, via_cost=7.5):
    """Signal nets only: counting zone nets would reward removing GND stitching vias."""
    return (sum(v for n, v in b.length.items() if n not in b.zone_nets)
            + via_cost * sum(c for k, c in b.vias.items() if k[0] not in b.zone_nets))


def score(pcb):
    d = drc(pcb)
    return (d["open"], sum(d["errors"].values()), round(routing_cost(Board(pcb)), 1)), d
