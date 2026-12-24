"""Layer 1, after the engine: a frontier model looks at the finished board and changes the spec, or says it is done.

Each round is one request without history: the facts, the spec, a report and pictures of the best board so far. The answer may only add to the spec.
The engine then goes on from that board under the new spec, and both are kept only if it finds a better board, so a bad patch costs time and nothing else.
A keepout stays in the spec only if the better board's parts really left it.
"""
import copy
import json
import math
import tempfile
from pathlib import Path

from . import clean, manager, render
from .board import Board
from .evaluate import problems, score, triage
from .loop import Harness, Limits
from .manager import CapReached, NoAnswer, _list, _mm, _object, _text
from .project import board_file, copy_project
from .search import Layout, Search, _shape
from .spec import Spec, clear_of
from .tools import Tools

ROUNDS, TRIES, SIZE, WORST = 2, 2, 1400, 8   # TRIES: the first answer and one corrected one; WORST: nets listed

SCHEMA = _object(
    seen=_text, done={"type": "boolean"}, decouple=_list(_object(part=_text, serves=_text)), apart=_list(_object(a=_text, b=_text, mm=_mm)),
    keepout=_list(_object(x0=_mm, y0=_mm, x1=_mm, y1=_mm, why=_text)), route_first=_list(_text))

PROMPT = """You are the lead engineer reviewing one block of a PCB. A deterministic program placed and routed it by your spec. It minimises track length, vias, crossings, untidy rows and each capacitor's distance to the pin its spec entry names. You cannot move parts or tracks; you can only change the spec, and the program then continues from this board.

You get the netlist facts, the spec, a report and pictures of the board. All positions are in mm, as on the pictures' axes; y grows downwards. Judge the circuit first and the looks second: a part can look well placed beside a chip it does not serve, so check each one against the facts. A schematic draws a part beside what it serves.

seen: what is wrong and why, in at most four sentences.
done: true if no change of the spec is likely to give a clearly better board. Then leave the lists empty.
decouple: capacitors to give an owner, or a different one: the pin each must stand beside, such as "U4.5", or "U4" if any of its supply pins will do. The owner may be a part that stays. Without an entry nothing holds a supply capacitor near the chip it serves. Leave out those that are right.
apart: more pairs of nets that must keep a distance in mm. An existing rule can only grow.
keepout: boxes no movable part may stand in, though tracks may cross them, to clear a way for nets that are open or take long detours. Make a box no larger than that needs: every part must still fit elsewhere in place_bbox.
route_first: the nets the router should take first, in order, replacing the list in the spec; empty keeps it.
Change only what the report or the pictures give you a reason to change."""


def patch(spec, a, folder):
    """The spec with the answer's changes, checked on the board in `folder`. ValueError says what to correct."""
    spec = copy.deepcopy(spec)
    scope, hard = spec["scope"], spec["hard_constraints"]
    if bad := sorted({n for n in [*a["route_first"], *(n for r in a["apart"] for n in (r["a"], r["b"]))]} - {*scope["allowed_nets"]}):
        raise ValueError(f"rules may only name nets in allowed_nets; not these: {bad}")
    new = {}
    for d in a["decouple"]:
        if new.setdefault(d["part"], d["serves"]) != d["serves"]:
            raise ValueError(f"decouple gives {d['part']} two owners")
    spec["decouple"] = {**spec.get("decouple", {}), **new}
    for r in a["apart"]:
        old = next((o for o in hard["apart"] if {o["a"], o["b"]} == {r["a"], r["b"]}), None)
        if old and r["mm"] < old["mm"]:
            raise ValueError(f"apart {r['a']} / {r['b']} is {old['mm']} mm now; a rule may not be loosened")
        hard["apart"] = [o for o in hard["apart"] if o is not old] + [r]
    scope["keepout"] = scope.get("keepout", []) + [[k["x0"], k["y0"], k["x1"], k["y1"]] for k in a["keepout"]]
    spec["route_first"] = a["route_first"] or spec.get("route_first", [])
    t = Tools(folder, Spec.parse(spec))   # runs every check of the spec
    if a["keepout"]:
        Search(t, scope["allowed_refs"]).evict({})   # is there room outside the boxes?
    return spec


def report(folder, spec, d, start_drc, tried=()):
    """The board in words. `d` is its DRC."""
    s = Spec.parse(spec)
    t = Tools(folder, s)
    b, refs = t.board, s.scope.allowed_refs
    pads = {r: [p for ps in [*b.pads.values(), b.loose] for p in ps if p.ref == r] for r in b.poses}
    sc = score(b, d, s, start_drc)
    rows = [f"DRC errors added {sc[0]}, open connections {sc[1]}, rules broken {sc[3]}, cost {sc[4]} mm. {clean.terms(b, refs, s.decouple)}", "",
            "PROBLEMS", *(problems(d, start_drc, scope=s.scope) or ["none"]), *(text for _, text in s.violations(b))]
    allowed = [n for n in s.scope.allowed_nets if n not in b.zone_nets]
    opens = sorted({n for n in allowed if any(f"open: {n}:" in p for p in rows)})
    rows += [f"In the way of {n}: {', '.join(t.blockers(n)) or 'nothing on the straight line'}" for n in opens]
    rows += ["", "SUPPLY CAPACITORS, and the distance to the pin they serve"]
    ground, supplies = max(b.pads, key=lambda n: len(b.pads[n])), {n for r in s.net_width for n in r.nets} | b.zone_nets
    for r in (r for r in refs if r[0] == "C" and len(pads[r]) == 2):
        if owner := s.decouple.get(r):
            rows.append(f"{r} serves {owner}: {clean._stray(b, pads[r], pads, owner):.1f} mm")
        elif len(nets := {p.net: p for p in pads[r]}) == 2 and ground in nets and (net := next(n for n in nets if n != ground)) in supplies:
            near = sorted((round(math.dist(nets[net][3:5], q[3:5]), 1), f"{q.ref}.{q.name}") for q in b.pads[net] if len(pads[q.ref]) > 2)
            rows.append(f"{r} ({net}) has NO entry in the spec; pins of its supply nearby: {', '.join(f'{pin} {mm} mm' for mm, pin in near[:3])}")
    rows += ["", "NETS WITH THE LONGEST DETOURS", *(f"{n['net']}: {n['length_mm']} mm and {n['vias']} vias, direct {n['ideal_mm']} mm" for n in triage(b, {n for n in allowed if len(b.pads[n]) > 1})[:WORST]),
             "", "MOVABLE PARTS: centre and angle", *(f"{r}: {b.poses[r][0]:.1f}, {b.poses[r][1]:.1f}, {b.poses[r][2]:.0f}" for r in refs)]
    if tried:
        rows += ["", "CHANGES ALREADY TRIED ON THIS BOARD WITHOUT A BETTER RESULT", *map(json.dumps, tried)]
    return "\n".join(rows)


def pictures(folder, spec, d, out):
    """Placement (one per side with movable parts) and copper as PNGs in `out`: ([path], [legend])."""
    b, s = Board(board_file(folder)), Spec.parse(spec)
    refs, allowed = s.scope.allowed_refs, [n for n in s.scope.allowed_nets if n not in b.zone_nets and len(b.pads[n]) > 1]
    opens = [n for n in allowed if any(r.startswith(f"open: {n}:") for r in problems(d))]
    box = s.scope.place_bbox
    common = dict(parts=refs, fence=box, bbox=[box[0] - 2, box[1] - 2, box[2] + 2, box[3] + 2], size=SIZE, marks=[["K", *k] for k in s.scope.keepout])
    views = [dict(common, active_layer=l) for l in render.sides(b, refs)] + [dict(common, target=[*opens, *(r["net"] for r in triage(b, set(allowed)))][0], open=opens)]
    paths = [Path(out) / f"view{i}.png" for i in range(len(views))]
    return paths, [render.render_to_png(b, p, v) + " A box marked K = a keepout." * bool(s.scope.keepout) for p, v in zip(paths, views)]


def request(folder, spec, f, d, start_drc, out, tried=()):
    """(text, pictures) of one round."""
    paths, legends = pictures(folder, spec, d, out)
    return "\n\n".join([manager.text(f), "SPEC\n" + json.dumps(spec), "REPORT\n" + report(folder, spec, d, start_drc, tried),
                        *(f"PICTURE {i}: {l}" for i, l in enumerate(legends, 1))]), paths


def review(frontier, folder, spec, f, d, start_drc, tried=(), **note):
    """(answer, patched spec); the spec is None if the model is done or TRIES answers did not pass."""
    with tempfile.TemporaryDirectory() as out:
        asked, paths = request(folder, spec, f, d, start_drc, out, tried)
        told, answer = asked, None
        for k in range(TRIES):
            try:
                answer = frontier.ask(PROMPT, told, SCHEMA, paths, attempt=k, **note)
                if answer["done"] or not any(answer[k] for k in ("decouple", "apart", "keepout", "route_first")):
                    return answer, None
                return answer, patch(spec, answer, folder)
            except NoAnswer:
                continue
            except ValueError as e:
                told = f"{asked}\n\nYOUR LAST ANSWER\n{json.dumps(answer)}\n\nIt was refused: {e}\nCorrect that and answer in full again."
        return answer, None


def engine(folder, out, spec, start_drc, seconds, seed, nudge=()):
    """Go on from the board in `folder` under `spec`, first moving the parts in `nudge` to their owners: (score at the start, best score), both by `spec` and with errors counted from `start_drc`."""
    policy = Layout(seed, None, seconds, nudge=nudge)
    h = Harness(folder, out, Limits(seconds=seconds, **policy.limits), Spec.parse(spec), start_drc)
    policy.tools = h.tools
    try:
        r = h.run(policy)
    finally:
        h.log(type="search", trace=policy.trace)
    return tuple(r["start"]), tuple(r["best"])


def unmet(folder, refs, boxes):
    """The keepout boxes one of `refs` still stands in. The engine moves no part into a box, but its polish can improve a board whose parts never left one."""
    b = Board(board_file(folder))
    return [k for k in boxes if not all(clear_of([k], *_shape(b, r, b.poses[r][:2], 0)) for r in refs)]


def improve(frontier, folder, spec, f, start_drc, out, drc, rounds=ROUNDS, seconds=900, seed=0, run=engine, **note):
    """Up to `rounds` of review and engine. `out` gets log.json, the runs, and the best board and its spec in best/ and spec.json."""
    out, folder, tried, log = Path(out), Path(folder), [], []
    out.mkdir(parents=True)
    for k in range(1, rounds + 1):
        try:
            answer, new = review(frontier, folder, spec, f, drc(board_file(folder)), start_drc, tried, round=k, **note)
        except CapReached as e:   # keep what the earlier rounds found
            answer, new = str(e), None
        log.append(dict(round=k, answer=answer, spec=new))
        if new:
            before, best = run(folder, out / f"round{k}", new, start_drc, seconds, seed + 100 * k, [d["part"] for d in answer["decouple"]])
            log[-1].update(before=before, best=best, kept=best < before)
            if best < before:
                folder, old, tried = out / f"round{k}" / "best", spec["scope"].get("keepout", []), []
                spec, scope = new, new["scope"]
                if stuck := unmet(folder, scope["allowed_refs"], scope["keepout"][len(old):]):   # better tracks on the old placement: these boxes did not do that
                    spec = {**new, "scope": {**scope, "keepout": [k for k in scope["keepout"] if k not in stuck]}}
                    log[-1]["unmet"] = stuck
                    tried.append(dict(keepout=stuck, result="no layout that keeps these boxes clear beat this placement, so they are not in the spec"))
            else:
                tried.append({x: answer[x] for x in ("decouple", "apart", "keepout", "route_first")})
        (out / "log.json").write_text(json.dumps(log, indent=1))
        if not new:
            break
    copy_project(folder, out / "best")
    (out / "spec.json").write_text(json.dumps(spec, indent=1))
    return log
