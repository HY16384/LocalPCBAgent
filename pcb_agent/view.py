"""See what a run did: the board before and after every step, in a browser. It only reads, and follows a run that is still going.

    python -m pcb_agent.view            then open http://127.0.0.1:8765
    python -m pcb_agent.view --host NAME    also answer to NAME, such as a tailnet name behind `tailscale serve`
"""
import argparse
import functools
import http.server
import json
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

from .board import Board, ideal_length, outline
from .evaluate import drc
from .project import board_file, copy_project
from .render import corners

ROOT = Path(__file__).resolve().parent.parent
SAVED = ("best", "kept", "reverted_to_best")   # the loop saves a snapshot for these, in order, also when it then goes back,
# except a revert the policy asked for: that one has no score and saves nothing
DRC_LOCK = threading.Lock()
plain = lambda net: net.replace("{slash}", "/")


def say(r):
    """One edit as a title, the effect on each net, and whether it did anything."""
    a, res = r["args"], r["result"]
    nets = ", ".join(plain(str(n)) for n in a.get("nets") or [a.get("net", "")])
    how = [f"avoiding vias (cost {a['via_cost']:g})"] if isinstance(a.get("via_cost"), (int, float)) and a["via_cost"] > 7.5 else []
    how += ["with layer preferences"] if a.get("layer_costs") else []
    title = {"place_near": f"Move {a.get('ref')} next to {a.get('pad')}" + (f" ({a['side']})" if a.get("side") else ""),
             "place_at": f"Move {a.get('ref')} to ({a.get('x')}, {a.get('y')})",
             "move_component": f"Move {a.get('ref')} by ({a.get('dx')}, {a.get('dy')}) mm", "rotate_component": f"Turn {a.get('ref')} by {a.get('angle')}°",
             "rip_up_nets": f"Remove the tracks of {nets}",
             "place_group": "Move " + ", ".join((f"{m.get('ref')} next to {m['pad']}" + (f" ({m['side']})" if m.get("side") else "")) if m.get("pad") else f"{m.get('ref')} to ({m.get('x')}, {m.get('y')})" for m in a.get("moves") or [])}.get(r["tool"], " ".join([f"Reroute {nets}", *how]))
    if r["type"] == "finish_moves":
        title = f"Automatic: route what the moves left open ({nets})"
    elif a.get("route") is False:
        title += ", routing later"
    if not res.get("ok"):
        return dict(title=title, state="refused", detail=res.get("reason", ""), nets=[])
    return dict(title=title, state="done" if res.get("changed") else "nothing", detail="" if res.get("changed") else "The router found nothing different.",
                nets=[dict(net=n, length=v["length_mm"], vias=v["vias"]) for n, v in (res.get("nets") or {}).items()])


def steps(log):
    """One row per transaction, with the snapshots before and after it. A step that was undone still has its own snapshot."""
    out, edits, now, saved = [], [], "0001", 1
    for r in log:
        if r["type"] in ("edit", "finish_moves"):
            edits.append({**say(r), "note": r.get("note", "")})
        elif r["type"] == "transaction":
            new = r["verdict"] in SAVED and r["score"] is not None
            saved += new
            out.append(dict(n=r["n"], verdict=r["verdict"], score=r["score"], best=r["best"], at=r.get("elapsed_s"), problems=r.get("problems") or [],
                            rules=r.get("constraint_violations") or [], before=now, after=f"{saved:04d}" if new else r["snapshot"], edits=edits))
            edits, now = [], r["snapshot"]
    if log and log[-1]["type"] != "finish":   # the transaction in progress: its board is the work folder
        out.append(dict(n=len(out) + 1, verdict="working", score=None, best=out[-1]["best"] if out else log[0]["score"], at=None, problems=[], rules=[], before=now, after="work", edits=edits))
    return out


def read_log(path):
    rows = []
    for line in path.read_text().splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:   # the last line of a run that is still writing
            break
    return rows


@functools.lru_cache(1000)
def brief(path, mtime):
    log = read_log(path)
    if not log or log[0]["type"] != "start":
        return None
    end = log[-1] if log[-1]["type"] == "finish" else None
    best = next((r["best"] for r in reversed(log) if "best" in r), log[0]["score"])
    return dict(run=str(path.parent.relative_to(ROOT / "runs")), task=path.parent.name, label=path.parent.parent.name, policy=log[0].get("model") or log[0]["policy"],
                start=log[0]["score"], best=best, finished=bool(end), seconds=end and end["seconds"], changed=mtime,
                started=mtime - end["seconds"] if end else getattr(path.stat(), "st_birthtime", mtime))   # the log has no clock time; its file appears a few seconds after the start


def runs():
    """Every run folder, newest first."""
    rows = [b for p in (ROOT / "runs").rglob("log.jsonl") if (b := brief(p, p.stat().st_mtime))]
    return sorted(({**b, "live": not b["finished"] and time.time() - b["changed"] < 600} for b in rows), key=lambda b: -b["changed"])


def folder(run, snap):
    """Only runs that exist and snapshots inside them: both names come from the browser."""
    if not any(r["run"] == run for r in runs()):
        raise KeyError(run)
    home = ROOT / "runs" / run
    if snap == "work":
        return home / "work"
    if snap == "designer":   # the board the task was made from, found by its file name
        name = board_file(home / "work").name
        return next(p.parent for p in (ROOT / "runs/m0/src").glob(f"*/{name}"))
    if not snap.isdigit():
        raise KeyError(snap)
    return home / "snapshots" / snap


@functools.lru_cache(64)
def shapes(path, mtime):
    """What the page needs to draw a board and judge its nets."""
    b = Board(path)
    flat = lambda pts: [round(v, 3) for p in pts for v in p]
    boxes = {}
    for ref in b.poses:
        own = [q for ps in [*b.pads.values(), b.loose] for p in ps if p.ref == ref for q in corners(p, .1)]
        box = corners(b.yards[ref]) if ref in b.yards else own and [(x, y) for x, y in zip((min(own)[0], max(own)[0], max(own)[0], min(own)[0]),
              (min(y for _, y in own), min(y for _, y in own), max(y for _, y in own), max(y for _, y in own)))]
        if ref and box:
            boxes[ref] = dict(box=flat(box), at=b.poses[ref][:3], back=b.poses[ref][3] == "B.Cu")
    return dict(tracks=[dict(net=c.net, layer=c.layer, w=c.size, p=flat([c.points[0], *([c.mid] if c.mid else []), c.points[1]])) for c in b.copper if c.kind != "via"],
                vias=[dict(net=c.net, w=c.size, p=flat(c.points)) for c in b.copper if c.kind == "via"],
                pads=[dict(net=p.net, name=f"{p.ref}.{p.name}", p=flat(corners(p)), front=any(l in ("F.Cu", "*.Cu") for l in p.layers), back=any(l in ("B.Cu", "*.Cu") for l in p.layers))
                      for ps in [*b.pads.values(), b.loose] for p in ps],
                parts=boxes, outline=[flat(w) for w in outline(b)], zones=sorted(b.zone_nets),
                nets={n: dict(length=round(b.length(n), 1), vias=b.vias(n), ideal=round(ideal_length(ps), 1)) for n, ps in b.pads.items() if len(ps) > 1})


@functools.lru_cache(256)
def faults(path, mtime):
    """Open connections and DRC errors with their positions, from KiCad itself."""
    with tempfile.TemporaryDirectory() as tmp:   # KiCad leaves a settings file beside the board it checks
        d = drc(copy_project(path.parent, tmp))
    row = lambda kind, v: dict(kind=kind, type=v["type"], text=plain(" ↔ ".join(sorted(i["description"] for i in v["items"]))),   # sorted: KiCad swaps the two ends between boards
                                p=[[i["pos"]["x"], i["pos"]["y"]] for i in v["items"] if "pos" in i and not i["description"].startswith("Zone")])   # a pour's position is just one corner
    return [row("open", u) for u in d["unconnected_items"]] + [row("error", v) for v in d["violations"] if v["severity"] == "error"]


def run_info(run):
    home = folder(run, "0001").parent.parent
    log = read_log(home / "log.jsonl")
    info = next(r for r in runs() if r["run"] == run)
    rows = steps(log)
    best = next((s["after"] for s in reversed(rows) if s["verdict"] == "best"), "0001")
    spec = log[0].get("spec") or {}
    try:
        folder(run, "designer")
        designer = True
    except StopIteration:
        designer = False
    return {**info, "goal": spec.get("goal", ""), "scope": spec.get("scope") or {}, "steps": rows, "best_snap": best, "designer": designer,
            "stop": log[-1].get("stop"), "images": log[0].get("images")}


def answer(path, q):
    if path == "/runs":
        return runs()
    if path == "/run":
        return run_info(q["run"])
    pcb = board_file(folder(q["run"], q["snap"]))
    if path == "/board":
        return shapes(pcb, pcb.stat().st_mtime)
    if path == "/drc":
        if any(r["live"] for r in runs()):   # KiCad would take time away from the run being measured
            return {"busy": True}
        if not DRC_LOCK.acquire(blocking=False):   # waiting would hold one of the browser's few connections, and enough of them freeze the page
            return {"busy": True}
        try:
            return faults(pcb, pcb.stat().st_mtime)
        finally:
            DRC_LOCK.release()
    raise KeyError(path)


class Handler(http.server.BaseHTTPRequestHandler):
    hosts = {"127.0.0.1", "localhost"}

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        kind, code = "application/json", 200
        if self.headers.get("Host", "").split(":")[0] not in self.hosts:   # another web page must not read the boards
            return self.send_error(403)
        try:
            if url.path == "/":
                body, kind = Path(__file__).with_name("view.html").read_bytes(), "text/html; charset=utf-8"
            else:
                body = json.dumps(answer(url.path, dict(urllib.parse.parse_qsl(url.query)))).encode()
        except (KeyError, FileNotFoundError, StopIteration) as e:
            body, code = json.dumps({"error": f"not found: {e}"}).encode(), 404
        except (ValueError, IndexError, RuntimeError) as e:   # a board caught while the run was writing it
            body, code = json.dumps({"error": str(e)}).encode(), 503
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--host", action="append", default=[], help="another name browsers may use to reach this server")
    a = p.parse_args()
    Handler.hosts = Handler.hosts | set(a.host)
    print(f"open http://127.0.0.1:{a.port}", flush=True)
    http.server.ThreadingHTTPServer(("127.0.0.1", a.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
