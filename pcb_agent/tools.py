"""Edit tools. Every edit is atomic: it is built and verified on a scratch copy, then replaces the board."""
import collections
import contextlib
import json
import math
import re
import subprocess
import tempfile
import time
from pathlib import Path

from .board import Board, changed_nets, moved, point_to_track, top_blocks
from .evaluate import drc, errors, open_nets
from .krt import krt, pattern
from .project import board_file, copy_project
from .spec import Classes, Spec


class Rejected(Exception):
    """The edit was refused and the board is unchanged."""


class Tools:
    NAMES = ("rip_up_nets", "reroute_net", "move_component", "rotate_component")

    def __init__(self, work, spec=None, krt_timeout=300):
        self.work, self.spec, self.krt_timeout = Path(work), spec or Spec(), krt_timeout
        self.scope = self.spec.scope
        self.pcb = board_file(work)
        self.board = Board(self.pcb)
        self.classes = Classes(self.pcb)
        self.spec.check(self.board, self.classes)
        self.widths = {n: w for n in self.board.pads if (w := self.board.widths(n))}   # of the starting board
        self.known = {"violations": []}          # latest full DRC, set by the transaction loop
        self.ms = collections.Counter()          # time spent since the loop last cleared it

    def reload(self):
        self.board = Board(self.pcb)

    def call(self, name, args):
        if name not in self.NAMES:
            raise Rejected(f"unknown tool {name!r}")
        try:
            return getattr(self, name)(**args)
        except TypeError as e:
            raise Rejected(f"bad arguments for {name}: {e}") from e

    # --- tools ---

    def rip_up_nets(self, nets):
        """Ripping up half of a differential pair takes the other half with it."""
        self._routable(nets)
        nets = sorted({*nets, *(p for n in nets if (p := self._partner(n)))})
        self._routable(nets)
        zone = sorted(set(nets) & self.board.zone_nets)
        if zone:
            raise Rejected(f"zone nets are never ripped up as a whole: {zone}")
        with self._scratch() as s:
            s.write(s.board.without(self._unlocked(nets)))
            return self._accept(s, set(nets))

    def reroute_net(self, net, layer_costs=None, via_cost=None, waypoints=None):
        """via_cost is in mm of track. layer_costs maps copper layer names to multipliers; -1 forbids a layer."""
        nets = [net] + ([p] if (p := self._partner(net)) else [])
        self._routable(nets)
        options = []
        if via_cost is not None:
            if not 0 <= via_cost <= 1000:
                raise Rejected("via_cost must be between 0 and 1000 mm")
            options += ["--via-cost", round(via_cost * 10)]
        if layer_costs:
            layers = re.findall(r'^\s*\(\d+ "([^"]+\.Cu)"', self.board.text, re.M)
            if set(layer_costs) - set(layers):
                raise Rejected(f"unknown layers {sorted(set(layer_costs) - set(layers))}; the board has {layers}")
            options += ["--layers", *layers, "--layer-costs", *[layer_costs.get(l, 1) for l in layers]]
        if net in self.board.zone_nets:
            if options or waypoints:
                raise Rejected("a zone net can only have its open pads reconnected, so it takes no options")
            with self._scratch() as s:
                self._route(s, [net])
                return self._accept(s, {net})
        if waypoints and len(nets) > 1:
            raise Rejected("waypoints are not supported for differential pairs")
        self._unlocked(nets)
        with self._scratch() as s:
            guide = self._draw_guide(s, net, waypoints) if waypoints else None
            incomplete = self._route(s, nets, "--force-reroute", *options, *(["--guide-corridor", "--guide-corridor-layer", guide] if guide else []))
            if guide:
                s.write(_without_layer(s.board.text, guide))
            result = self._accept(s, set(nets))
        # The router's view of the requested nets only. The DRC at the end of the transaction is what counts.
        result["incomplete"] = incomplete or not all(any(c.net == n for c in self.board.copper) for n in nets)
        if waypoints:
            tracks = [c for c in self.board.copper if c.net == net and c.kind != "via"]
            result["waypoint_miss_mm"] = [round(min((point_to_track(w, c) for c in tracks), default=math.inf), 2) for w in waypoints]
        return result

    def move_component(self, ref, dx, dy):
        return self._pose(ref, dx, dy, 0)

    def rotate_component(self, ref, angle):
        return self._pose(ref, 0, 0, angle)

    # --- shared steps ---

    def _pose(self, ref, dx, dy, angle):
        b = self.board
        if ref not in b.poses:
            raise Rejected(f"unknown part {ref!r}")
        if not self.scope.can_move(ref):
            raise Rejected(f"{ref} may not be moved")
        if not (dx or dy or angle % 360):
            raise Rejected("the move is zero")
        nets = b.nets_of(ref)
        zone, signal = nets & b.zone_nets, nets - b.zone_nets
        signal |= {p for n in signal if (p := self._partner(n))}
        if signal:
            self._routable(signal)
        with self._scratch() as s:
            s.write(b.without(self._unlocked(signal) + b.local_zone_copper(ref)))
            x, y, rot, _ = b.poses[ref]
            self._run(s, "py_placer/place_pose.py", "set", ref, round(x + dx, 4), round(y + dy, 4),
                      "--rot", (rot + angle) % 360, "--allow-routed")
            if any(not self.scope.inside((p.x, p.y)) for ps in s.board.pads.values() for p in ps if p.ref == ref):
                raise Rejected(f"{ref} would leave allowed_bbox")
            # place_pose does not check pads against existing tracks.
            d = self._drc(s)
            hit = errors(d, ref) - errors(self.known, ref)
            del hit["starved_thermal"]   # its zone copper is not reconnected yet; the final DRC still counts this
            if hit:
                raise Rejected(f"{ref} would collide there: {dict(hit)}")
            # Zone nets with no open pads are left out, because KRT may add copper elsewhere on them.
            self._route(s, sorted(signal) + sorted(zone & open_nets(d)))
            result = self._accept(s, nets | signal, {ref}, b.local_zone_copper(ref))
        still = sorted(open_nets(self._drc(self)) & (nets | signal))
        return {**result, "open": still}

    def _routable(self, nets):
        if not nets or isinstance(nets, str):
            raise Rejected("give a list of at least one net")
        unknown = [n for n in nets if n not in self.board.pads]
        locked = [n for n in nets if not self.scope.can_route(n)]
        if unknown or locked:
            raise Rejected(f"unknown nets {unknown}" if unknown else f"nets outside allowed_nets: {locked}")

    def _unlocked(self, nets):
        mine = [c for c in self.board.copper if c.net in nets]
        if any(c.locked for c in mine):
            raise Rejected(f"KiCad-locked copper on {sorted({c.net for c in mine if c.locked})}")
        return mine

    def _partner(self, net):
        return self.spec.partner(self.board, net)

    def _route(self, s, nets, *options):
        pairs = [n for n in nets if self._partner(n) in nets]
        rest = [n for n in nets if n not in pairs]
        # Left alone, KRT narrows a power trace to the board minimum when space is tight, and DRC accepts it.
        # So ask for a width explicitly. KRT may still neck down at small pads;
        # _accept rejects the result if the net ends up too narrow.
        jobs = [("py_router/route_diff.py", [n, p], self._width(n)) for n in pairs if n < (p := self._partner(n))]
        width = self._width
        jobs += [("py_router/route.py", group, w) for (w, _), group in
                 sorted(_grouped(rest, lambda n: (width(n), self._neck(n))).items(), key=lambda kv: -(kv[0][0] or 0))]
        incomplete = False
        for script, group, w in jobs:
            if group:
                report = s.out / "report.json"
                report.unlink(missing_ok=True)
                rule, paired = self.spec.pair(group[0]), script.endswith("route_diff.py")
                with _min_width(s.pcb, self._neck(group[0])):
                    self._run(s, script, "--nets", *map(pattern, group), *options, *(["--track-width", w] if w else []),
                              *(["--diff-pair-gap", rule.gap_mm, "--diff-pair-intra-match", "--length-match-tolerance", rule.max_skew_mm] if rule else []),
                              "--json-out", report)
                r = json.loads(report.read_text()) if report.exists() else {}
                if paired and (len(r.get("routed_diff_pairs", ())) != 1 or r.get("uncoupled_diff_pairs")
                                       or r.get("single_ended_diff_pairs")):
                    # KRT falls back to two separate traces, which DRC and the score would both accept.
                    raise Rejected(f"could not route {group} as a coupled pair")
                incomplete |= r.get("pad_pairs_connected", 0) < r.get("pad_pairs_total", 0)
        return incomplete

    def _width(self, net):
        """The width to ask KRT for: the Manager's rule, else the main width the net started with, else its net class."""
        if rule := self.spec.rule(net):
            return rule.min_width_mm
        if pair := self.spec.pair(net):
            return pair.width_mm
        if net in self.board.zone_nets:
            return None
        return self.widths[net][1] if net in self.widths else self.classes.width(net)

    def _neck(self, net):
        rule = self.spec.rule(net)
        return rule.neck_width_mm if rule else None

    def _draw_guide(self, s, net, waypoints):
        layer = next((l for l in (f"User.{i}" for i in range(1, 10)) if f'(layer "{l}")' not in s.board.text), None)
        if not layer:
            raise Rejected("no free User layer for the waypoint guide")
        pads = self.board.pads[net]
        a, z = max(((p, q) for p in pads for q in pads), key=lambda pq: math.dist(pq[0][3:5], pq[1][3:5]))
        if math.dist(a[3:5], waypoints[0]) > math.dist(z[3:5], waypoints[0]):
            a, z = z, a
        pts = [a[3:5], *waypoints, z[3:5]]
        lines = "".join(f'\t(gr_line (start {p[0]:.4f} {p[1]:.4f}) (end {q[0]:.4f} {q[1]:.4f}) (stroke (width 0.1) (type default)) (layer "{layer}"))\n'
                        for p, q in zip(pts, pts[1:]))
        s.write(s.board.text.rstrip()[:-1] + lines + ")\n")
        return layer

    def _scratch(self):
        return _Scratch(self.work)

    def _run(self, s, script, *args):
        out = s.out / s.pcb.name
        out.unlink(missing_ok=True)
        try:
            rc, secs, log = krt(script, s.pcb, out, *args, timeout=self.krt_timeout)
        except subprocess.TimeoutExpired:
            self.ms["krt_ms"] += self.krt_timeout * 1000
            raise Rejected(f"{Path(script).name} timed out after {self.krt_timeout} s")
        self.ms["krt_ms"] += round(secs * 1000)
        if rc or not out.exists():
            why = [l for l in log.splitlines() if re.search(r"REFUSED|error|refus", l, re.I) and "JSON" not in l]
            raise Rejected(f"{Path(script).name}: {(why or [log[-300:]])[-1][:400]}")
        # Only the board comes back. KRT's version of the rule files is left behind in the scratch folder.
        s.write(out.read_text())

    def _drc(self, where):
        t = time.monotonic()
        d = drc(where.pcb)
        self.ms["drc_ms"] += round((time.monotonic() - t) * 1000)
        return d

    def _accept(self, s, nets, refs=frozenset(), stripped=()):
        """Check what actually changed against what was allowed, then make the scratch board current."""
        a, b = self.board, s.board
        extra_nets, extra_refs = changed_nets(a, b) - nets, moved(a, b) - refs
        if extra_nets or extra_refs:
            raise Rejected(f"the router changed items outside the request: {sorted(extra_nets)[:5]} {sorted(extra_refs)[:5]}")
        key = lambda c: (c.net, c.kind, tuple(sorted(c.points)), c.mid, c.layer, c.size)
        lost = a.counts() - b.counts() - collections.Counter(map(key, stripped))
        lost = {k[0] for k in lost} & a.zone_nets
        if lost:
            raise Rejected(f"the router removed zone-net copper elsewhere on {sorted(lost)}")
        for n in sorted(changed_nets(a, b)):
            if self.spec.rule(n) or self.spec.pair(n):
                old, now = self.spec.violations(a, n), self.spec.violations(b, n)
                if (len(now), round(sum(v[0] for v in now), 2)) > (len(old), round(sum(v[0] for v in old), 2)):
                    raise Rejected("; ".join(v[1] for v in now[:3]))
            elif n in a.zone_nets:
                continue
            elif n not in self.widths:   # unrouted at the start, so hold it to its net class
                if (w := self.classes.width(n)) and (now := b.widths(n)) and now[0] < .9 * w:
                    raise Rejected(f"{n} averages {now[0]:.2f} mm wide; its net class asks for {w} mm")
            elif too_narrow(self.widths.get(n), b.widths(n)):
                raise Rejected(f"{n} would be narrowed: (average, main, narrowest tenth) goes from "
                               f"{[round(w, 2) for w in self.widths[n]]} to {[round(w, 2) for w in b.widths(n)]} mm")
        new = b.counts() - a.counts()
        if any(not self.scope.inside(p) for k in new for p in k[2]):
            raise Rejected("the new copper leaves allowed_bbox")
        changed = bool(new or a.counts() - b.counts() or refs)
        delta = {n: {"length_mm": [round(a.length(n), 1), round(b.length(n), 1)], "vias": [a.vias(n), b.vias(n)]}
                 for n in sorted(changed_nets(a, b))}
        self.pcb.write_text(b.text)
        self.board = b
        return {"changed": changed, "nets": delta}


def _grouped(items, key):
    out = collections.defaultdict(list)
    for i in items:
        out[key(i)].append(i)
    return out


@contextlib.contextmanager
def _min_width(pcb, width):
    """Raise the minimum track width in a scratch project for one routing call, so KRT stops necking at the rule's limit."""
    pro = Path(pcb).with_suffix(".kicad_pro")
    if not width:
        yield
        return
    old = pro.read_text()
    data = json.loads(old)
    data.setdefault("board", {}).setdefault("design_settings", {}).setdefault("rules", {})["min_track_width"] = width
    pro.write_text(json.dumps(data))
    try:
        yield
    finally:
        pro.write_text(old)


def too_narrow(old, new):
    """The average catches general narrowing; the narrowest tenth catches one long thin stretch."""
    return bool(old and new) and (new[0] < .9 * min(old[:2]) or new[2] < .9 * old[2])


def _without_layer(text, layer):
    """Remove the guide lines. The layer was unused before they were drawn, so nothing else is on it."""
    for start, end in reversed(list(top_blocks(text))):
        block = text[start:end]
        if block.startswith("(gr_line") and f'(layer "{layer}")' in block:
            text = text[:start] + text[end:]
    return text


class _Scratch:
    """A throwaway project copy. Anything raised inside the `with` block leaves the real board untouched."""

    def __init__(self, work):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "out"
        self.out.mkdir()
        self.pcb = copy_project(work, Path(self.tmp.name) / "in")
        self.board = Board(self.pcb)

    def write(self, text):
        self.pcb.write_text(text)
        self.board = Board(self.pcb)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.tmp.cleanup()
