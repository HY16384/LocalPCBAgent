"""Waypoints, layer costs, differential pairs, fast-DRC agreement and labelled crops."""
from m0lib import *
sys.path[:0] = [str(KRT / "py_router")]
W = ROOT / "runs/m0/misc"
src = copy_project(ROOT / "runs/m0/src/vl53l9cx", W / "in"); a = Board(src); net = "/CAM_GPIO"
def route(label, *args, inp=src, script="py_router/route.py", want={net}):
    out = W / label / src.name; out.parent.mkdir(parents=True, exist_ok=True); rc, secs, log = krt(script, inp, out, *args)
    (out.parent / "log.txt").write_text(log)
    if not out.exists(): print(label, "rc", rc, "NO OUTPUT", log[-500:]); return None, log
    restore_rules(src, out); b = Board(out)
    by = collections.Counter(k[3] for k in b.tracks if k[0] in want)
    print(label, "rc", rc, "%.1fs" % secs, "outside", sorted(changed_nets(Board(inp), b) - want)[:5], "layers", dict(by), "score", score(out)[0]); return b, log
route("base", "--nets", net, "--force-reroute")
cu = re.findall(r'^\t\t\(\d+ "([^"]+\.Cu)"', src.read_text(), re.M); print("layers", cu)
route("only_back", "--nets", net, "--force-reroute", "--layers", *cu, "--layer-costs", *[1 if l == "B.Cu" else 50 for l in cu])
p1, p2 = [p[2:] for p in a.pads[net]]; mx, my = (p1[0]+p2[0])/2, (p1[1]+p2[1])/2
L = math.dist(p1, p2); off = (-(p2[1]-p1[1])/L*2, (p2[0]-p1[0])/L*2); way = (mx+off[0], my+off[1])
g = W / "guide_in" / src.name; copy_project(src.parent, g.parent); t = g.read_text().rstrip(); assert t.endswith(")")
line = lambda s, e: f'\t(gr_line (start {s[0]:.3f} {s[1]:.3f}) (end {e[0]:.3f} {e[1]:.3f}) (stroke (width 0.1) (type default)) (layer "User.1"))\n'
g.write_text(t[:-1] + line(p1, way) + line(way, p2) + ")\n")
b, log = route("corridor", "--nets", net, "--force-reroute", "--guide-corridor", inp=g)
if b:
    for n, bb in (("original", a), ("corridor", b)):
        print("  nearest track end to waypoint,", n, "%.2f mm" % min(math.dist(way, q) for k in bb.tracks if k[0] == net for q in k[1]))
    print("  log:", [l[:160] for l in log.splitlines() if re.search("corridor|waypoint", l, re.I)][:6])
for name in ("tof", "battery-charger", "interface", "vl53l9cx", "fpga"):
    pcb = ROOT / f"runs/m0/src/{name}/{name}.kicad_pcb"; j = W / f"{name}.fast.json"
    rc, secs, log = krt("py_router/check_drc.py", pcb, "--clearance-margin-mm", 0.0005, "--quiet", "--json", j)
    f = json.loads(j.read_text()) if j.exists() else {}
    print("fast DRC", name, "rc", rc, "%.1fs" % secs, f.get("by_type"), "| kicad", dict(drc(pcb)["errors"]))
from kicad_parser import parse_kicad_pcb
from route_render import BoardRenderer, load_font
pcb = parse_kicad_pcb(str(src)); r = BoardRenderer(pcb, size=1200); nid = next(i for i, n in pcb.nets.items() if n.name == net)
x0, x1 = sorted((p1[0], p2[0])); y0, y1 = sorted((p1[1], p2[1])); r.set_view((x0-3, y0-3, x1+3, y1+3))
hi = [s for s in pcb.segments if s.net_id == nid]; hv = [v for v in pcb.vias if v.net_id == nid]
def labels(d, rr):
    tr = next(v for v in vars(rr).values() if hasattr(v, "pt")); font = load_font(13 * getattr(rr, "ss", 2)); seen = []
    for s in sorted(pcb.segments, key=lambda s: -math.dist((s.start_x, s.start_y), (s.end_x, s.end_y))):
        n = pcb.nets[s.net_id].name
        if n in seen: continue
        x, y = tr.pt((s.start_x+s.end_x)/2, (s.start_y+s.end_y)/2)
        if 0 < x < 2400 and 0 < y < 2400:
            seen.append(n); bb = d.textbbox((x, y), n, font=font); d.rectangle(bb, fill=(0, 0, 0)); d.text((x, y), n, font=font, fill=(255, 255, 255))
t0 = time.time(); r.frame(highlight_segments=hi, highlight_vias=hv, overlays=[labels]).save(W / "crop.png"); print("render %.2fs" % (time.time()-t0))
