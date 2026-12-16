"""Authoritative DRC, the Board Score and triage."""
import collections
import json
import re
import subprocess
import tempfile
from pathlib import Path

from .board import Board, ideal_length

CLI = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
VIA_COST_MM = 7.5


def drc(pcb, save=False):
    """KiCad's own DRC with zones refilled. save=True also writes the refilled zones to the board."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "drc.json"
        p = subprocess.run([CLI, "pcb", "drc", "--format", "json", "--severity-all", "--refill-zones",
                            *(["--save-board"] if save else []), "-o", str(out), str(pcb)],
                           capture_output=True, text=True, timeout=300)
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


def problems(d, inside=lambda pt: True, limit=8):
    """Open connections and DRC errors in words, so a policy can see what its last transaction broke.
    Only those that touch its area are listed: it can't fix the rest."""
    near = lambda v: any("pos" not in i or inside((i["pos"]["x"], i["pos"]["y"])) for i in v["items"])
    rows = ["open: " + " <-> ".join(i["description"] for i in u["items"]) for u in d["unconnected_items"] if near(u)]
    rows += [f"{v['type']}: " + " / ".join(i["description"] for i in v["items"]) for v in d["violations"] if v["severity"] == "error" and near(v)]
    return rows[:limit] + ([f"and {len(rows) - limit} more"] if len(rows) > limit else [])


def routing_cost(b):
    """Signal nets only: counting zone nets would reward removing GND stitching vias."""
    return round(sum(b.length(n) + VIA_COST_MM * b.vias(n) for n in {c.net for c in b.copper} - b.zone_nets), 1)


def score(b, d, spec=None):
    """Compared as a tuple; lower is better. The third tier counts violations of the spec's hard constraints."""
    return len(d["unconnected_items"]), sum(errors(d).values()), len(spec.violations(b)) if spec else 0, routing_cost(b)


def triage(b, nets=None):
    """Signal nets, worst first, by how far their cost exceeds an ideal direct route. Unrouted nets only appear when named in `nets`."""
    rows = []
    for n in ({c.net for c in b.copper} if nets is None else set(nets)) - b.zone_nets:
        if len(b.pads[n]) < 2:
            continue
        length, vias, ideal = b.length(n), b.vias(n), ideal_length(b.pads[n])
        rows.append(dict(net=n, length_mm=round(length, 2), vias=vias, ideal_mm=round(ideal, 2),
                         detour=round(length / ideal, 2) if ideal else None,
                         excess_mm=round(length + VIA_COST_MM * vias - ideal, 2)))
    return sorted(rows, key=lambda r: (-r["excess_mm"], r["net"]))
