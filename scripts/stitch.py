"""Join what is still open to its pour on finished boards (pcb_agent/stitch.py). The boards given stay as they are.

    stitch.py OUT FOLDER...      each project folder's stitched copy goes to OUT/<its path under runs>, with stitch.json beside the copies
"""
import json, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT)]
from pcb_agent.stitch import stitch


def run(job):
    folder, out = job
    began = time.monotonic()
    r = dict(stitch(folder, out), seconds=round(time.monotonic() - began))
    print(f"{out.name}: {r['before']} openings of pours, {r['after']} left, {len(r['vias'])} vias and {r['tracks']} tracks added, {r['seconds']} s", *r["left"], sep="\n   ", flush=True)
    return out.name, r


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    out, folders = Path(sys.argv[1]), [Path(p).resolve() for p in sys.argv[2:]]
    jobs = [(p, out / ("-".join(p.relative_to(ROOT / "runs").parts) if p.is_relative_to(ROOT / "runs") else p.name)) for p in folders]
    if there := [str(o) for _, o in jobs if o.exists()]:
        raise SystemExit(f"already there: {there}")
    with ThreadPoolExecutor(3) as pool:
        rows = dict(pool.map(run, jobs))
    (out / "stitch.json").write_text(json.dumps(rows, indent=1))
    print(f"closed {sum(r['before'] - r['after'] for r in rows.values())} of {sum(r['before'] for r in rows.values())} openings on {len(rows)} boards")
