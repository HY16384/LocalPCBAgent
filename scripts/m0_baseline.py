"""Plain autorouter baseline: strip all tracks and vias, keep placement and pours, route, score by the original rules."""
from m0lib import *
from m0_move import top_blocks
OUT = ROOT / "runs/m0/baseline"
for name in sys.argv[1:] or ["tof", "vl53l9cx", "battery-charger", "interface", "fpga"]:
    src = ROOT / f"runs/m0/src/{name}/{name}.kicad_pcb"; pcb = copy_project(src.parent, OUT / name)
    text = pcb.read_text()
    for s, e in reversed(list(top_blocks(text))):
        if text[s+1:e].split(None, 1)[0] in ("segment", "arc", "via"): text = text[:s] + text[e:]
    pcb.write_text(text); out = pcb.with_name(name + "_auto.kicad_pcb"); row = dict(board=name, human=score(src)[0], stripped=score(pcb)[0])
    try:
        rc, secs, log = krt("py_router/autoroute.py", pcb, out, "--board-rules", "--keep-placement", safe=False, timeout=1500)
        (pcb.parent / "log.txt").write_text(log); row.update(rc=rc, secs=round(secs))
        if out.exists():
            row["rules_changed"] = [r for r in diff_keys(rules(src), rules(out)) if "/kicad_routing_tools" not in r][:4]
            restore_rules(src, out); sc, d = score(out); row.update(auto=sc, errors=dict(d["errors"]), moved=len(moved(Board(src), Board(out))))
        else: row["log"] = log[-400:]
    except subprocess.TimeoutExpired: row["timeout"] = 1500
    print(json.dumps(row), flush=True)
