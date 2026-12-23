"""Authoritative DRC, the Board Score and triage."""
import collections
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import clean
from .board import Board, ideal_length, kids, sexpr, top_blocks, val
from .project import copy_project

CLI = shutil.which("kicad-cli") or "kicad-cli"
VIA_COST_MM = 7.5
MAX_OPEN = 40   # an unrouted board would fill a model's whole context


def drc(pcb, save=False):
    """KiCad's own DRC with zones refilled. save=True also writes the refilled zones to the board."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "drc.json"
        p = subprocess.run([CLI, "pcb", "drc", "--format", "json", "--severity-all", "--refill-zones",
                            *(["--save-board"] if save else []), "-o", str(out), str(pcb)],
                           capture_output=True, text=True, timeout=300,
                           env={**os.environ, "KICAD_DOCUMENTS_HOME": tmp})   # KiCad looks for add-on libraries in ~/Documents, and hangs there while macOS waits for permission
        if p.returncode or not out.exists():
            raise RuntimeError(f"kicad-cli DRC failed: {p.stdout}{p.stderr}")
        d = json.loads(file_names(out.read_text(), Path(pcb).read_text()))
    d.pop("date", None)
    return d


def file_names(report, board):
    """KiCad reports a net stored as A{slash}B as A/B. Put the stored name back, so nets match ours."""
    for n in set(re.findall(r'\(net (?:\d+ )?"([^"]*\{slash\}[^"]*)"', board)):
        report = report.replace(f"[{n.replace('{slash}', '/')}]", f"[{n}]")
    return report


def errors(d, ref=None):
    """DRC errors by type, optionally only those that name one part."""
    word = re.compile(rf"(?<![\w-]){re.escape(ref)}(?![\w-])") if ref else None
    return collections.Counter(v["type"] for v in d["violations"] if v["severity"] == "error"
                               and (not word or any(word.search(i["description"]) for i in v["items"])))


def open_nets(d):
    return {m.group(1) for u in d["unconnected_items"] for i in u["items"]
            if (m := re.search(r"\[(.+?)\] (?:of|on) ", i["description"]))}


def _place(i):
    """One end of an open connection in words. KiCad gives a pour's corner as its place, which says nothing."""
    text, at = i["description"], f" at ({i['pos']['x']:.1f}, {i['pos']['y']:.1f})" if "pos" in i else ""
    if m := re.search(r"[Pp]ad (\S+) \[.*?\] of (\S+)", text):
        return f"{m[2]}.{m[1]}{at}"
    if m := re.match(r"Zone .*\] on (.+?)(?:, priority.*)?$", text):
        return f"the pour on {m[1]}"
    return text[:1].lower() + re.sub(r" \[.*?\]|, length [\d.]+ mm", "", text[1:]) + at


def problems(d, start=None, limit=8, scope=None):
    """Every open connection on the board and every DRC error the run has added, in words, so a policy can see what it broke.
    `start` is the DRC of the starting board: errors that were there already are only counted.
    KiCad reports one error per track, and which of two pads it names depends on the order of the file. With the `scope` of a spec, an error away from the
    block's nets and parts is an old one if the start had one of its kind at the same item."""
    zone = lambda i: i["description"].startswith("Zone ")
    rows, pieces = [], list(d.get("cut_off", []))
    for u in d["unconnected_items"]:
        a, b = u["items"][0], u["items"][-1]
        net = (m := re.search(r"\[(.+?)\] (?:of|on) ", a["description"])) and m[1]
        if zone(a) and zone(b):
            rows.append(f"open: the {net} pour is split: " + (pieces.pop(0) + " is cut off from the rest" if pieces else f"{_place(a)} is in pieces"))
        else:
            far = "" if zone(a) or zone(b) or "pos" not in a or "pos" not in b else f", {math.hypot(a['pos']['x'] - b['pos']['x'], a['pos']['y'] - b['pos']['y']):.1f} mm apart"
            rows.append(f"open: {net}: {_place(a)} <-> {_place(b)}{far}")
    if len(rows) > MAX_OPEN:
        rows = rows[:MAX_OPEN] + [f"and {len(rows) - MAX_OPEN} more open connections"]
    said = lambda v: f"{v['type']}: " + " / ".join(i["description"] for i in v["items"])
    key = lambda v: (v["type"], *sorted(re.sub(r", length [\d.]+ mm", "", i["description"]) for i in v["items"]))
    bad = lambda d: [v for v in d["violations"] if v["severity"] == "error"]
    same = lambda v: {(v["type"], i["description"], str(i.get("pos"))) for i in v["items"]}
    pad = lambda i: re.search(r"[Pp]ad .*\] of (\S+)", i["description"])
    ours = lambda i: scope.can_move(m[1]) if (m := pad(i)) else zone(i) or not (m := re.search(r"\[(.+?)\]", i["description"])) or scope.can_route(m[1])   # our tracks can spoil a pour anywhere
    old, new = bad(start or {"violations": []}), bad(d)
    for match in (lambda v, o: same(v) == same(o), lambda v, o: key(v) == key(o), lambda v, o: scope and same(v) & same(o) and not any(map(ours, v["items"]))):
        rest = []
        for v in new:
            if o := next((o for o in old if match(v, o)), None):
                old.remove(o)
            else:
                rest.append(v)
        new = rest
    for n, v in enumerate(new):
        at = next((i["pos"] for i in v["items"] if "pos" in i and not zone(i)), None)
        new[n] = "new " + said(v) + (f" at ({at['x']:.1f}, {at['y']:.1f})" if at else "")
    rows += new[:limit] + ([f"and {len(new) - limit} more new errors"] if len(new) > limit else [])
    kept = len(bad(d)) - len(new)
    return rows + ([f"{kept} DRC errors were there from the start"] if kept else [])


def split_pour(d):
    return any(all(i["description"].startswith("Zone ") for i in u["items"]) for u in d["unconnected_items"])


def filled(pcb, near=1):
    """[(net, {layer: [(outline, whether a via or through-hole pad joins it to other layers)], smallest first})], one for each pour.
    `near`: mm between a pad and a piece that still count as joined, for the thermal gap; with 0 its copper has to reach the pad.
    This runs a second DRC on a copy, to get the filled copper."""
    with tempfile.TemporaryDirectory() as tmp:
        pcb = copy_project(Path(pcb).parent, tmp)
        drc(pcb, save=True)
        b = Board(pcb)
    out = []
    for z in (sexpr(b.text[slice(*s)]) for s in top_blocks(b.text) if b.text.startswith("(zone", s[0])):
        net = (val(z, "net_name") or val(z, "net") or [""])[-1]
        if net not in b.zone_nets:
            continue
        links = [(c.points[0], c.size / 2) for c in b.copper if c.net == net and c.kind == "via"] \
            + [(p[3:5], math.hypot(p.w, p.h) / 2 + near) for p in b.pads[net] if "*.Cu" in p.layers]
        pieces = collections.defaultdict(list)
        for f in kids(z, "filled_polygon"):
            pieces[val(f, "layer")[0]].append([(float(q[1]), float(q[2])) for q in kids(kids(f, "pts")[0], "xy")])
        joined = lambda w: any(_inside(at, w) or min(math.dist(at, q) for q in w) <= r for at, r in links)
        out.append((net, {layer: [(w, joined(w)) for w in sorted(ways, key=_area)] for layer, ways in pieces.items()}))
    return out


def _area(w):
    return abs(sum(a[0] * c[1] - c[0] * a[1] for a, c in zip(w, w[1:] + w[:1]))) / 2


def cut_off(pcb):
    """The pieces of each pour that nothing joins to the rest, smallest first: KiCad says that a pour is split, but not where or on which layer. Call it only when split_pour says so."""
    out = []
    for _, layers in filled(pcb):
        for layer, ways in layers.items():
            for w, joined in ways[:-1]:   # the largest piece on a layer is the pour itself
                if not joined:
                    xs, ys = zip(*w)
                    out.append((_area(w), f"the piece on {layer} at x {min(xs):.1f} to {max(xs):.1f}, y {min(ys):.1f} to {max(ys):.1f}"))
    return [text for _, text in sorted(out)]


def _inside(pt, way):
    return sum((a[1] > pt[1]) != (c[1] > pt[1]) and pt[0] < a[0] + (pt[1] - a[1]) * (c[0] - a[0]) / (c[1] - a[1]) for a, c in zip(way, way[1:] + way[:1])) % 2 == 1


def routing_cost(b):
    """Signal nets only: counting zone nets would reward removing GND stitching vias."""
    return round(sum(b.length(n) + VIA_COST_MM * b.vias(n) for n in {c.net for c in b.copper} - b.zone_nets), 1)


def score(b, d, spec=None, start=None):
    """Compared as a tuple; lower is better: (DRC errors added since `start`, open connections, DRC errors, hard-constraint violations, routing cost).
    With `cleanliness` in the spec, the last one also counts crossings, parts out of line and stray capacitors, in mm.
    Errors added come first, counted per type, so a board that trades open connections for new errors never wins."""
    added = sum((errors(d) - errors(start)).values()) if start else 0
    tidy = clean.penalty(b, [r for r in b.poses if spec.scope.can_move(r)], owners=spec.decouple) if spec and spec.cleanliness else 0
    return added, len(d["unconnected_items"]), sum(errors(d).values()), len(spec.violations(b)) if spec else 0, round(routing_cost(b) + tidy, 1)


def triage(b, nets=None):
    """Signal nets, worst first, by how far their cost exceeds an ideal direct route. Unrouted nets only appear when named in `nets`."""
    rows = []
    for n in ({c.net for c in b.copper} if nets is None else set(nets)) - b.zone_nets:
        if len(b.pads[n]) < 2:
            continue
        length, vias, ideal = b.length(n), b.vias(n), ideal_length(b.pads[n])
        rows.append(dict(net=n, length_mm=round(length, 2), vias=vias, pads=len(b.pads[n]), ideal_mm=round(ideal, 2),
                         detour=round(length / ideal, 2) if ideal else None,
                         excess_mm=round(length + VIA_COST_MM * vias - ideal, 2)))
    return sorted(rows, key=lambda r: (-r["excess_mm"], r["net"]))
