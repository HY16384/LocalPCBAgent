"""Milestone 1 "done when" checks on a real board: exact restore, and a deliberately bad route gets fixed."""
import json, shutil, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
from pcb_agent.evaluate import drc, score
from pcb_agent.loop import Harness, Limits
from pcb_agent.policies import Scripted
from pcb_agent.project import Snapshots, copy_project, fingerprint
from pcb_agent.tools import Tools
NAME, NET = (sys.argv[1:3] + ["vl53l9cx", "/CAM_GPIO"][len(sys.argv) - 1:])[:2]
out = ROOT / "runs/m1/check" / NAME; shutil.rmtree(out, ignore_errors=True)
bad = out / "bad"; copy_project(ROOT / "runs/m0/src" / NAME, bad)
t = Tools(bad); original = score(t.board, drc(t.pcb)); snaps = Snapshots(bad, out / "snaps"); snap = snaps.save(); before, report = fingerprint(bad), drc(t.pcb)
xs, ys = zip(*[(p.x, p.y) for ps in t.board.pads.values() for p in ps])
corners = [[min(xs), min(ys)], [max(xs), min(ys)], [max(xs), max(ys)], [min(xs), max(ys)]]
best = None
for c in corners:                                   # send the net towards each corner, keep the worst legal result
    way = [c[0] * .7 + sum(xs) / len(xs) * .3, c[1] * .7 + sum(ys) / len(ys) * .3]
    r = t.call("reroute_net", {"net": NET, "waypoints": [way]}); s = score(t.board, drc(t.pcb)); print("waypoint", way, r, s)
    if s[:3] == original[:3] and (best is None or s > best[0]): best = (s, snaps.save())
    snaps.restore(snap); t.reload()
assert fingerprint(bad) == before and drc(t.pcb) == report, "restore is not exact"; print("restore: same files and same DRC report")
assert best and best[0][3] > original[3] + 5, "no legal bad route found"
snaps.restore(best[1]); print("original", original, "bad", best[0])
r = Harness(bad, out / "run", Limits(transactions=6)).run(Scripted()); print(json.dumps(r))
assert r["best"] < best[0]; print("recovered %.0f%% of the added cost" % (100 * (best[0][3] - r["best"][3]) / (best[0][3] - original[3])))
