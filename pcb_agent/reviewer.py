"""The gate between routing and stitching: what is wrong with a finished block, and whether a fix made it better.

faults()   counts what DRC, the spec and the distances of capacitors can prove. Free, and always first.
review()   one request without history: a model looks at the pictures for what no count shows, such as a part in the way of others.
compare()  one request: the boards before and after a fix, as X and Y in random order.
The score takes no part: PHASE3_STEP4_PLAN.md, section 9, shows it at odds with an engineer's choice between two finished boards.
"""
import collections
import json
import random
import tempfile
from pathlib import Path

from . import clean, critic, manager, render
from .board import Board
from .evaluate import drc, open_nets, problems, triage
from .manager import NoAnswer, _list, _object, _text
from .project import board_file
from .spec import Spec

FAR, WATCH = 8, 5   # mm from a capacitor to its pin: a fault, and worth a look. On the 16 ranked boards of Phase 2 to 3 the best had up to 6.3
TRIES, ISSUES, SIZE, SEEN = 2, 3, 1400, 4   # SEEN: nets a picture can highlight
KINDS = ("stranded_part", "blocked_corridor", "long_detour", "cap_far_from_pin", "other")

ISSUE = _object(kind=_text, parts=_list(_text), nets=_list(_text), wrong=_text, fix=_text)
REVIEW = _object(seen=_text, verdict=_text, issues=_list(ISSUE))
COMPARE = _object(seen=_text, better=_text, why=_text, issues=_list(ISSUE))

LOOK = """You get the netlist facts, the spec, a report and pictures. Positions are in mm, as on the pictures' axes; y grows downwards. Both kinds of picture look from the front, also at parts on the back; pads of the other side are drawn hollow. Check each part against the facts: a part can look tidy beside a chip it does not serve.

What makes a layout of such a block good: every part stands beside the pins it works with, supply capacitors above all; connections are short and local, on one layer where that is easy; parts stand in rows without blocking the way of others; no net wanders around or across the chip although a direct way exists or could be made by moving a part or two.

An issue is one change that would make the board clearly better:
- kind: """ + ", ".join(KINDS) + """
- parts, nets: the names of what it concerns, from allowed_refs and allowed_nets. An issue without any is dropped.
- wrong: what is wrong and what it does to the circuit or to other nets, in one sentence with places in mm.
- fix: what to move where, or what to reroute, in one sentence."""

PROMPT = """You are a senior PCB engineer. A colleague hands you one finished block and asks: may this go out, or does something have to be fixed first?

""" + LOOK + """

seen: how the block is laid out, and the weakest points, in at most four sentences.
verdict: "pass" or "fix". Every layout could be a little better, and each fix costs time and can spoil what is good. So "fix" is for a fault you would send back to a colleague: a part far from what it serves, or one that forces other nets into long ways round. A longer track, an extra via or an uneven row alone is a pass. If in doubt, pass.
issues: at most 3, the worst first; empty if the verdict is "pass"."""

CHOOSE = """You are a senior PCB engineer. Two colleagues laid out the same block, X and Y. Both have the same number of rule errors and open connections. Which one would you build?

""" + LOOK + """

seen: what sets the two apart, in at most four sentences.
better: "X", "Y", or "same" if you would not mind either.
why: the reason, in one sentence.
issues: at most 3 on the board you chose (on X if "same") that must still be fixed before it goes out; empty if it may go out as it is, or if in doubt."""


def _broken(spec, b):
    """{what a rule is about: [(mm, text)]} of every rule the board breaks."""
    out = {}
    for kind, rules in (("width", spec.net_width), ("pair", spec.diff_pair), ("apart", spec.apart)):
        for r in rules:
            for net in r.nets if kind == "width" else [None]:
                if v := r.violations(b, net):
                    out[kind, net or tuple(r.nets)] = v
    return out


def faults(folder, spec, start, start_drc, d=None):
    """What must be fixed, counted from the board in `start`: {signals, added, rules, far}, each a list of texts. Not faults by themselves: `watch`, capacitors
    a little far out and rules the start broke just as much, and `pours`, open connections that stitching may close."""
    spec, pcb = Spec.parse(spec), board_file(folder)
    b, old, d = Board(pcb), Board(board_file(start)), d or drc(pcb)
    was, rows = open_nets(start_drc), problems(d, start_drc, limit=10 ** 6, scope=spec.scope)
    opened = {n: [r for r in rows if r.startswith((f"open: {n}:", f"open: the {n} pour"))] or [f"open: {n}"] for n in sorted(open_nets(d))}
    ours = lambda n: spec.scope.can_route(n) or n not in was
    before, now = _broken(spec, old), _broken(spec, b)
    mm = lambda v: sum(x for x, _ in v)
    worse = {k for k, v in now.items() if mm(v) > mm(before.get(k, ())) + 1e-6}
    pads = collections.defaultdict(list)
    for p in (p for ps in [*b.pads.values(), b.loose] for p in ps):
        pads[p.ref].append(p)
    away = sorted(((clean._stray(b, pads[r], pads, o), r, o) for r, o in spec.decouple.items() if r[0] == "C"), reverse=True)
    said = lambda v: f"{v[1]} stands {v[0]:.1f} mm from {v[2]}, the pin it serves"
    return dict(signals=[r for n, v in opened.items() if n not in b.zone_nets and ours(n) for r in v], added=[r for r in rows if r.startswith("new ")],
                rules=[t for k in now if k in worse for _, t in now[k]], far=[said(v) for v in away if v[0] > FAR],
                watch=[said(v) for v in away if WATCH < v[0] <= FAR] + [f"{t} (as on the start board)" for k in now if k not in worse for _, t in now[k]],
                pours=[r for n, v in opened.items() if n in b.zone_nets for r in v])


HARD = ("signals", "added", "rules", "far")
found = lambda t: [x for k in HARD for x in t[k]]
more = lambda new, old: any(len(new[k]) > len(old[k]) for k in HARD)   # of any one kind: a new error is no fair price for a closed net
fewer = lambda new, old: not more(new, old) and any(len(new[k]) < len(old[k]) for k in HARD)


def _told(folder, spec, t, start_drc, d):
    """One board in words. critic.report without its first line, which is the score."""
    rows = [f"Faults found by the checks: {'; '.join(found(t)) or 'none'}", *(f"Worth a look: {w}" for w in t["watch"]), *(f"Will be joined later, no issue here: {p}" for p in t["pours"])]
    return "\n".join(rows) + "\n\n" + critic.report(folder, spec, d, start_drc).split("\n", 2)[2]


def pictures(boards, spec, out):
    """([PNG], [legend]) of each board in {name: Board}: placement and copper for each side with movable parts, with the same nets coloured on all."""
    s, some = Spec.parse(spec), next(iter(boards.values()))
    nets = [n for n in s.scope.allowed_nets if n not in some.zone_nets and len(some.pads[n]) > 1]
    cost = {x: {r["net"]: r["excess_mm"] for r in triage(b, set(nets))} for x, b in boards.items()}
    each = lambda n: [c[n] for c in cost.values()]
    nets.sort(key=lambda n: (max(each(n)) - min(each(n)) if len(boards) > 1 else each(n)[0]), reverse=True)   # where two boards differ most, or the longest detours
    x0, y0, x1, y1 = s.scope.place_bbox
    common = dict(parts=s.scope.allowed_refs, fence=s.scope.place_bbox, bbox=[x0 - 2, y0 - 2, x1 + 2, y1 + 2], size=SIZE)
    paths, legends = [], []
    for x, b in boards.items():
        for side in render.sides(b, s.scope.allowed_refs):
            for kind, view in (("placement", dict(common, active_layer=side)), ("copper", dict(common, target=nets[0], blockers=nets[1:SEEN], side=side))):
                paths.append(Path(out) / f"{x}-{kind}-{side}.png")
                legends.append(f"{x} {kind}, parts on the {'front' if side == 'F.Cu' else 'back'}: ".lstrip() + render.render_to_png(b, paths[-1], view))
    return paths, legends


def _issues(rows, spec):
    """The issues that name something of the block, without the names that are not in it."""
    s, out = Spec.parse(spec).scope, []
    for i in rows:
        i = dict(i, kind=i["kind"] if i["kind"] in KINDS else "other", parts=[r for r in i["parts"] if r in s.allowed_refs], nets=[n for n in i["nets"] if n in s.allowed_nets])
        if i["parts"] or i["nets"]:
            out.append(i)
    return out[:ISSUES]


def _ask(frontier, system, text, schema, paths, field, words, **note):
    """The answer, or None if TRIES answers were no use."""
    for k in range(TRIES):
        try:
            a = frontier.ask(system, text, schema, paths, attempt=k, **note)
            if a[field] in words:
                return a
        except NoAnswer:
            pass
    return None


def review(frontier, folder, spec, f, t, start_drc, d=None, **note):
    """{verdict: pass or fix, seen, issues}. Doubt means pass, and so does an answer that names nothing of the block."""
    d = d or drc(board_file(folder))
    with tempfile.TemporaryDirectory() as out:
        paths, legends = pictures({"": Board(board_file(folder))}, spec, out)
        text = "\n\n".join([manager.text(f), "SPEC\n" + json.dumps(spec), "REPORT\n" + _told(folder, spec, t, start_drc, d), *(f"PICTURE {i}: {l}" for i, l in enumerate(legends, 1))])
        a = _ask(frontier, PROMPT, text, REVIEW, paths, "verdict", ("pass", "fix"), **note)
    if not a:
        return dict(verdict="pass", seen="no usable answer", issues=[])
    issues = _issues(a["issues"], spec) if a["verdict"] == "fix" else []
    return dict(verdict="fix" if issues else "pass", said=a["verdict"], seen=a["seen"], issues=issues)


def compare(frontier, before, after, spec, f, start_drc, faulty, draw=random.SystemRandom().random, **note):
    """{better: before or after, why, issues}. `before` and `after` are folders, `faulty` their faults(). Only a clear preference for the new board counts:
    "same", or no usable answer, keeps the old one."""
    pair = [("before", before), ("after", after)]
    names = dict(zip("XY", pair if draw() < .5 else pair[::-1]))
    with tempfile.TemporaryDirectory() as out:
        paths, legends = pictures({x: Board(board_file(p)) for x, (_, p) in names.items()}, spec, out)
        text = "\n\n".join([manager.text(f), "SPEC\n" + json.dumps(spec), *(f"REPORT ON {x}\n" + _told(p, spec, faulty[who], start_drc, drc(board_file(p))) for x, (who, p) in names.items()),
                            *(f"PICTURE {i}: {l}" for i, l in enumerate(legends, 1))])
        a = _ask(frontier, CHOOSE, text, COMPARE, paths, "better", ("X", "Y", "same"), **note)
    if not a:
        return dict(better="before", why="no usable answer", issues=[], after_was=None)
    better = names[a["better"]][0] if a["better"] in names else "before"
    chosen = a["better"] if a["better"] in names else "X"
    return dict(better=better, said=a["better"], after_was=next(x for x, (who, _) in names.items() if who == "after"), seen=a["seen"], why=a["why"],
                issues=_issues(a["issues"], spec) if names[chosen][0] == better else [])   # on "same" they are about X, which may be the board not kept
