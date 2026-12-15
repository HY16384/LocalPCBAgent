import sys
from m0lib import *
BOARDS = sys.argv[1:] or ["tof", "battery-charger", "interface", "vl53l9cx", "fpga"]
W = ROOT / "runs/m0/probe"
for name in BOARDS:
    src = copy_project(ROOT / "runs/m0/src" / name, W / name / "in"); a = Board(src)
    print(f"\n=== {name}: score {score(src)[0]} zone nets {sorted(a.zone_nets)}")
    sig = [n for n in a.length if n not in a.zone_nets and 2 <= len(a.pads[n]) <= 4 and not n.endswith(("+", "-", "_P", "_N"))]
    sig.sort(key=lambda n: -a.length[n]); net = sig[0]
    print("  test net", net, "pads", len(a.pads[net]), "len %.1f vias %d" % (a.length[net], sum(v for k, v in a.vias.items() if k[0] == net)))
    def run(label, *args, safe=True, inp=src):
        out = W / name / label.replace(" ", "_") / src.name; out.parent.mkdir(parents=True, exist_ok=True)
        rc, secs, log = krt("py_router/route.py", inp, out, *args, safe=safe); (out.parent / "log.txt").write_text(log)
        if not out.exists(): print(f"  {label}: rc={rc} NO OUTPUT", log[-300:]); return None
        b = Board(out); d = diff_keys(rules(src), rules(out)); ch = changed_nets(a, b)
        print(f"  {label}: rc={rc} {secs:.1f}s | nets changed {len(ch)} outside request {sorted(ch-{args[1]})[:6]} | moved {len(moved(a,b))} | rule diffs {len(d)} {d[:3]} | len {b.length[net]:.1f} vias {sum(v for k,v in b.vias.items() if k[0]==net)} | score {score(out)[0]}")
        return out
    run("default flags", "--nets", net, "--force-reroute", safe=False)
    run("safe reroute", "--nets", net, "--force-reroute")
    run("safe undo", "--nets", net, "--undo")
    run("high via cost", "--nets", net, "--force-reroute", "--via-cost", 1000)
    if a.zone_nets:
        z = "GND" if "GND" in a.zone_nets else sorted(a.zone_nets)[0]
        run("zone undo", "--nets", z, "--undo")
        run("zone connect noop", "--nets", z)
