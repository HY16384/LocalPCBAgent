"""Move parts that have zone-net pads: strip only local zone copper, move, reconnect, verify."""
import sys
from m0lib import *


def top_blocks(text):
    depth = 0
    for m in TOKEN.finditer(text):
        if m.group() == "(":
            depth += 1
            if depth == 2: start = m.start()
        elif m.group() == ")":
            if depth == 2: yield start, m.end()
            depth -= 1


def local_zone_copper(path, ref, zone_nets):
    """Spans of zone-net tracks and vias that serve only `ref`'s pads."""
    text = Path(path).read_text(); items, pads = [], []
    for s, e in top_blocks(text):
        head = text[s+1:e].split(None, 1)[0]
        if head in ("segment", "arc", "via"):
            n = sexpr(text[s:e]); net = val(n, "net")[-1]
            pts = [tuple(map(float, val(n, "at")[:2]))] if head == "via" else [tuple(map(float, val(n, k))) for k in ("start", "end")]
            items.append((s, e, net, head, pts, None if head == "via" else val(n, "layer")[0]))
        elif head == "footprint":
            f = sexpr(text[s:e]); r = reference(f)
            at = [float(v) for v in val(f, "at")] + [0.0]; c, q = math.cos(math.radians(at[2])), math.sin(math.radians(at[2]))
            for p in kids(f, "pad"):
                if val(p, "net"):
                    pa = [float(v) for v in val(p, "at")] + [0.0]
                    pads.append((r, val(p, "net")[-1], at[0] + pa[0]*c + pa[1]*q, at[1] - pa[0]*q + pa[1]*c,
                                 *map(float, val(p, "size")), math.radians(pa[2]), val(p, "layers")))
    def on_pad(p, pt, layer):
        _, _, x, y, w, h, a, layers = p
        if layer and not any(l in (layer, "*.Cu") for l in layers): return False
        dx, dy = pt[0] - x, pt[1] - y
        return abs(dx*math.cos(a) - dy*math.sin(a)) <= w/2 + .01 and abs(dx*math.sin(a) + dy*math.cos(a)) <= h/2 + .01
    gone = set()
    for net in zone_nets:
        mine = [p for p in pads if p[0] == ref and p[1] == net]; others = [p for p in pads if p[0] != ref and p[1] == net]
        live = [i for i in items if i[2] == net]
        touch = lambda i, pt, l: any(math.dist(pt, q) < .01 for q in i[4]) and (l is None or i[5] is None or l == i[5])
        front = [(i, pt) for i in live for pt in i[4] if any(on_pad(p, pt, i[5]) for p in mine)]
        while front:
            i, pt = front.pop()
            if i[:2] in gone or any(on_pad(p, q, i[5]) for p in others for q in i[4]): continue
            gone.add(i[:2])
            for q in i[4]:
                nxt = [j for j in live if j[:2] not in gone and touch(j, q, i[5])]
                # A junction means shared copper, so stop there. A via plus one track is still one branch.
                if len([j for j in nxt if j[3] != "via"]) <= 1: front += [(j, q) for j in nxt]
    return text, sorted(gone, reverse=True)


def move(src, work, ref, dx, dy, base_errors=0):
    a = Board(src); nets = {n for n, ps in a.pads.items() if any(p[0] == ref for p in ps)}
    zone, sig = sorted(nets & a.zone_nets), sorted(nets - a.zone_nets)
    pcb = copy_project(src.parent, work); step = work / "step"; step.mkdir(); t = time.time()
    if sig:
        out = step / src.name; krt("py_router/route.py", pcb, out, "--nets", *sig, "--undo"); shutil.copy(out, pcb)
    text, gone = local_zone_copper(pcb, ref, zone)
    for s, e in gone: text = text[:s] + text[e:]
    pcb.write_text(text); stripped = Board(pcb)
    x, y, rot, _ = a.poses[ref]; out = step / src.name
    rc, _, log = krt("py_placer/place_pose.py", pcb, out, "set", ref, x + dx, y + dy, "--allow-routed")
    if rc: return dict(ok=False, why=f"place_pose rc={rc}", log=log[-400:])
    shutil.copy(out, pcb); restore_rules(src, pcb)
    hit = drc(pcb)["errors"] - drc(src)["errors"]   # place_pose does not check pads against existing tracks
    if hit: return dict(ok=False, why=f"collides after move {dict(hit)}")
    rc, secs, log = krt("py_router/route.py", pcb, out, "--nets", *sig, *zone); (work / "route.log").write_text(log)
    raw = diff_keys(rules(src), rules(out)); restore_rules(src, out)
    b, (sc, d) = Board(out), score(out); lost = {k[0] for k in stripped.copper() - b.copper()} & set(zone)
    return dict(ok=sc[0] == 0 and changed_nets(a, b) <= nets and moved(a, b) == {ref} and not [r for r in raw if "/kicad_routing_tools" not in r] and sc[1] <= base_errors and not lost,
                score=sc, stripped=len(gone), zone=zone, sig=sig, extra=sorted(changed_nets(a, b) - nets), moved=sorted(moved(a, b)),
                zone_lost=sorted(lost), errors=dict(d["errors"]), secs=round(time.time() - t, 1),
                open=[[i["description"][:70] for i in u["items"]] for u in d["unconnected_items"]][:3])


if __name__ == "__main__":
    for name in sys.argv[1:]:
        src = ROOT / "runs/m0/src" / name / f"{name}.kicad_pcb"; a = Board(src); base = score(src)[0]; print(f"\n=== {name} start {base}", flush=True)
        zp = collections.Counter(p[0] for n in a.zone_nets for p in a.pads[n]); allp = collections.Counter(p[0] for ps in a.pads.values() for p in ps)
        refs = [r for r in zp if r and r[0] in "CR" and allp[r] == 2]
        pick = ([r for r in refs if zp[r] == 2][:3] + [r for r in refs if zp[r] == 1][:3])
        for ref in pick:
            for dx, dy in ((.3, 0), (-.3, 0), (0, .3), (0, -.3)):
                res = move(src, ROOT / "runs/m0/move" / name / ref, ref, dx, dy, base[1])
                if "why" not in res: break
            print(ref, (dx, dy), json.dumps(res), flush=True)
