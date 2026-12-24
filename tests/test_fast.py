"""Checks that need neither KiCad nor the router.  python -m unittest discover tests"""
import collections
import http.client
import http.server
import json
import math
import random
import re
import tempfile
import threading
import types
import time
import unittest
from pathlib import Path
from unittest import mock

from pcb_agent import evaluate, loop, model, policies, search, tools, view
from pcb_agent.board import Board, Pad, ideal_length, overlap
from pcb_agent.krt import pattern
from pcb_agent.project import Snapshots, copy_project, fingerprint
from pcb_agent.spec import Apart, Classes, DiffPair, NetWidth, Scope, Spec, clear_of
from pcb_agent.tools import Rejected, Tools, _free_spots, _on_tracks, _open_pad, _radial_map, _spot_turn, too_narrow


def part(ref, x, net1, net2):
    pads = "".join(f'(pad "{i}" smd rect (at {dx} 0) (size 0.6 0.6) (layers "F.Cu") (net "{n}"))' for i, dx, n in ((1, -1, net1), (2, 1, net2)))
    return f'(footprint "x" (layer "F.Cu") (at {x} 0) (property "Reference" "{ref}") {pads})'


def track(net, *p, locked=""):
    return f'(segment (start {p[0]} {p[1]}) (end {p[2]} {p[3]}) (width 0.2) (layer "F.Cu") (net "{net}") {locked})'


BOARD = "(kicad_pcb " + "\n".join([
    '(layers (0 "F.Cu" signal) (2 "B.Cu" signal))',
    part("C1", 0, "SIG", "GND"), part("C2", 10, "SIG", "GND"), part("J1", 20, "SIG2", "GND"), part("R1", 30, "SIG2", "X(1)"),
    track("SIG", -1, 0, 9, 0), track("SIG2", 19, 0, 29, 0, locked="(locked yes)"),
    track("GND", 1, 0, 1, 2), '(via (at 1 2) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "GND"))',   # serves C1 only
    track("GND", 11, 0, 15, 0), track("GND", 15, 0, 21, 0),                                                   # shared by C2 and J1
    '(zone (net "GND") (layer "B.Cu"))', '(zone (net "SIG") (layer "F.Cu") (attr (teardrop (type padvia))))']) + ")"


class Fast(unittest.TestCase):
    def test_added_errors_outrank_open_connections(self):
        """hat-charger-far: closing 3 connections with 6 new clearance errors must not beat the clean start board."""
        err = lambda t: dict(type=t, severity="error", items=[])
        start = dict(unconnected_items=[{}] * 6, violations=[err("copper_edge_clearance")])
        worse = dict(unconnected_items=[{}] * 3, violations=[err("copper_edge_clearance")] + [err("clearance")] * 6)
        with mock.patch.object(evaluate, "routing_cost", lambda b: 1.0):
            first, then = evaluate.score(None, start, start=start), evaluate.score(None, worse, start=start)
        self.assertEqual((first[:3], then[:3]), ((0, 6, 1), (6, 3, 7)))
        self.assertLess(first, then)

    def test_apart_rule(self):
        """Edge-to-edge distance between two nets' tracks; checked by the spec, the score and every edit."""
        two = "(kicad_pcb (layers (0 \"F.Cu\" signal)) " + track("FB", 0, 0, 10, 0) + track("SW", 5, 1, 15, 1) + ")"
        (self.src / "b.kicad_pcb").write_text(two)
        b = Board(self.src / "b.kicad_pcb")
        self.assertAlmostEqual(Apart("FB", "SW", 1).gap(b)[0], .8)
        self.assertEqual(Apart("FB", "SW", .8).violations(b), [])
        self.assertEqual([round(v[0], 2) for v in Spec(apart=[Apart("FB", "SW", 1)]).violations(b, "SW")], [.2])
        crossing = two.replace(track("SW", 5, 1, 15, 1), track("SW", 5, 1, 5, -1))
        (self.src / "b.kicad_pcb").write_text(crossing)
        self.assertLess(Apart("FB", "SW", 1).gap(Board(self.src / "b.kicad_pcb"))[0], 0)
        b0 = Board(self.src / "b.kicad_pcb")
        classes = Classes(self.src / "b.kicad_pcb")
        for bad in (Apart("FB", "FB", 1), Apart("FB", "NOPE", 1), Apart("FB", "SW", 0)):
            self.assertRaises(ValueError, Spec(apart=[bad]).check, b0, classes)
        (self.src / "b.kicad_pcb").write_text(BOARD)
        t = Tools(self.src, Spec(apart=[Apart("SIG", "X(1)", 50)]))   # X(1) has no copper: nothing to hold apart yet
        self.assertTrue(t.call("rip_up_nets", {"nets": ["SIG"]})["changed"])

    def test_apart_is_sent_to_krt_and_enforced(self):
        """KRT gets the rule as --keep-away; an edit that still lays SIG too close to X(1) is refused."""
        (self.src / "b.kicad_pcb").write_text(BOARD[:-1] + track("X(1)", 31, 0, 31, 5) + ")")
        seen = []

        def fake_run(self_, s, script, *args):
            seen.append(args)
            s.write(s.board.text[:-1] + track("SIG", 30.5, 3, 30.5, 4) + ")")
        t = Tools(self.src, Spec(apart=[Apart("SIG", "X(1)", 1)]))
        with mock.patch.object(Tools, "_run", fake_run):
            self.assertRaisesRegex(Rejected, "apart: SIG and X[(]1[)]", t.call, "reroute_net", {"net": "SIG"})
        args = list(seen[0])
        self.assertEqual(args[args.index("--keep-away") + 1:args.index("--keep-away") + 4], ["SIG:X(1):1", "--keep-away-free", 1.5])

    def test_neck_is_sent_to_krt(self):
        """A rule with a neck asks for the full width as a power width, so KRT can neck at pads; without a neck only the track width goes."""
        seen = []

        def fake_run(self_, s, script, *args):
            rules = json.loads(s.pcb.with_suffix(".kicad_pro").read_text())
            seen.append((args[:args.index("--json-out")], rules["board"]["design_settings"]["rules"]["min_track_width"], rules.get("kicad_routing_tools")))

        def ask(neck, most):
            seen.clear()
            t = Tools(self.src, Spec(net_width=[NetWidth(["SIG"], .3, neck, most)]))
            before = t.pcb.with_suffix(".kicad_pro").read_text()
            with mock.patch.object(Tools, "_run", fake_run), t._scratch() as s:
                t._route(s, ["SIG"])
                self.assertEqual(s.pcb.with_suffix(".kicad_pro").read_text(), before)   # the record lasts one call
            return seen[0]
        args, least, roles = ask(.2, 2)
        self.assertEqual(args[2:], ("--power-nets", "SIG", "--power-nets-widths", .3, "--track-width", .2, "--neckdown-length", 1.5, "--neckdown-taper-length", .5))
        self.assertEqual(least, .2)
        self.assertEqual(set(roles["power_roles"]), {p.ref for p in Tools(self.src).board.pads["SIG"]})   # no branch of the net is thinned
        self.assertEqual((ask(.2, .3)[0][9], seen[0][0][11]), (0, .3))   # the taper alone fills a very short neck
        self.assertEqual(ask(.3, 2)[0][2:], ("--track-width", .3))
        self.assertIsNone(seen[0][2])

        def mid_track(self_, s, script, *args):   # this router necks where no pad is
            sizes.append(args[args.index("--track-width") + 1])
            if "--power-nets" in args:
                s.write(s.board.text[:-1] + track("SIG", 30, 3, 30, 4) + ")")
        sizes, t = [], Tools(self.src, Spec(net_width=[NetWidth(["SIG"], .3, .2, 2)]))
        with mock.patch.object(Tools, "_run", mid_track), t._scratch() as s:
            text = s.board.text
            t._route(s, ["SIG"])
            self.assertEqual((sizes, s.board.text), ([.2, .3], text))   # thrown away and routed without necks

    def test_worse_counts_then_sums(self):
        one, longer, two = [(1., "")], [(2., "")], [(.4, ""), (.4, "")]
        self.assertEqual([tools._worse(*p) for p in ((longer, one), (one, longer), (one, one), (two, longer), ([], one))], [True, False, False, True, False])

    def test_spec_file_with_milestone3_fields(self):
        d = dict(version=1, route_first=["X(1)"], macro_hints=[dict(ref="C1", near="C2.1", side="W")],
                 hard_constraints=dict(apart=[dict(a="SIG", b="X(1)", mm=1.0)]))
        (self.dir / "spec.json").write_text(json.dumps(d))
        s = Spec.load(self.dir / "spec.json")
        self.assertEqual((s.apart, s.route_first, s.macro_hints), ([Apart("SIG", "X(1)", 1.0)], ["X(1)"], d["macro_hints"]))
        t = Tools(self.src, s)
        for bad in ({"ref": "C1", "near": "C1.2"}, {"ref": "R999", "near": "C2.1"}):
            self.assertRaises(ValueError, Spec(macro_hints=[bad]).check, t.board, t.classes)

    def test_manager_fast_pass_then_escapes(self):
        """Mover places, Scripted runs out of ideas, one net stays open: a refused escape gets no polish, a worse one is reverted, then stop."""
        link = lambda pad, mm: dict(net="N" + pad, pins=2, nearest=pad, mm=mm)
        parts = [dict(ref="R1", connects=[link("U1.1", 9.0), link("U1.2", 3.0)]), dict(ref="R2", connects=[link("U1.3", 5.0)])]
        best = (0, 1, 0, 0, 9.)
        obs = lambda score=best, *hist: dict(results=[], parts=parts, movable=["R1", "R2"], suspects=[], score=score, best=best, history=list(hist))
        tx = lambda verdict, ok=True: dict(edits=[dict(ok=ok)], verdict=verdict, score=None)
        m = policies.Manager(seed=1, escapes=2, polish=2)
        acts = [m.act(obs()), m.act(obs(best, tx("best")))]
        self.assertEqual([a[0] for a in acts], ["place_group", "place_group"])   # Mover's batch, then the first escape
        self.assertEqual({mv["ref"] for mv in acts[1][1]["moves"]}, {"R1", "R2"})
        self.assertTrue(all(mv["pad"].startswith("U1.") for mv in acts[1][1]["moves"]))   # never a pad of a part that moves too
        self.assertEqual(m.act(obs(best, tx("no_change", ok=False)))[0], "place_group")    # refused: no polish, the next escape
        self.assertEqual(m.act(obs((0, 1, 0, 0, 12.), tx("kept")))[0], "revert")           # polish has nothing to do; the window ended worse
        self.assertEqual(m.act(obs(best, tx("reverted_to_best"))), ("escalate", {"reason": "escapes used up"}))

    def test_random_escape_draws_again(self):
        """R1 and R2 only reach each other; a draw of just those two must not end the run while R3 could move."""
        c = lambda pad: [dict(net="N", pins=2, nearest=pad, mm=3.0)]
        obs = dict(parts=[dict(ref="R1", connects=c("R2.1")), dict(ref="R2", connects=c("R1.1")), dict(ref="R3", connects=c("U1.1"))], movable=["R1", "R2", "R3"])
        self.assertTrue(all(policies.RandomEscape(seed).propose(obs) for seed in range(30)))

    def test_manager_fast_pass_ignores_refusals(self):
        """rp2350-clock-near: refused edits leave the board as it was, so they neither drift it back to the best board
        nor, when the same refusal comes again, use up the polish; the escape source then sees how often each refusal came."""
        row = lambda n: dict(net=n, open=False, vias=0, pads=2, ideal_mm=5.0, length_mm=9.0, excess_mm=4.0, blocking_nets=["B"])
        best, worse = (0, 2, 2, 0, 100.), (0, 2, 2, 0, 100.1)
        seen = []
        m = policies.Manager(escape=mock.Mock(name="x", propose=lambda o: seen.append(o["refusals"]) or None), escapes=1)
        obs = lambda score, verdict, ok=True, why="": dict(results=[], parts=[], movable=[], suspects=[row(n) for n in "PQRS"], score=score, best=best,
                                                         history=[dict(edits=[dict(ok=ok, reason=why)], verdict=verdict, score=None)])
        pair = "could not route ['/USB_D+', '/USB_D-'] as a coupled pair"
        acts = [m.act(obs(worse, "kept")), m.act(obs(worse, "no_change", False, pair)), m.act(obs(worse, "no_change", False, pair)),
                m.act(obs(worse, "no_change", False, pair)), m.act(obs(worse, "kept"))]
        self.assertNotIn("revert", [a[0] for a in acts])   # 2 kept boards, 3 refusals: no drift back yet
        self.assertEqual(m.act(obs(worse, "kept"))[0], "revert")   # the third kept board without a gain
        self.assertEqual(m.phase, "fast")   # counted so far: 3 kept + the first refusal; the 2 repeats are free
        for _ in range(6):
            if m.act(obs(best, "kept"))[0] == "escalate":
                break
        self.assertEqual(seen, [{pair: 3}])

    def test_manager_reverts_new_errors_in_the_fast_pass(self):
        """hat-charger-far: Mover's first move added 6 errors; later moves must not build on that board."""
        parts = [dict(ref=r, connects=[dict(net="N", pins=2, nearest="U1.1", mm=9.0)]) for r in ("R1", "R2")]
        o = dict(results=[], parts=parts, movable=["R1", "R2"], suspects=[], best=(0, 6, 0, 0, 9.), history=[])
        m = policies.Manager()
        self.assertEqual(m.act({**o, "score": o["best"]})[0], "place_group")
        self.assertEqual(m.act({**o, "score": (6, 3, 6, 0, 9.), "history": [dict(edits=[dict(ok=True)], verdict="kept", score=None)]})[0], "revert")
        self.assertEqual(m.act({**o, "score": o["best"], "history": [dict(edits=[], verdict="reverted_to_best", score=None)]})[0], "place_near")
        self.assertEqual((m.streak, m.drift), (0, 0))

    def test_manager_fast_revert_does_not_count_toward_stall(self):
        """A revert in the fast pass resets drift and must not eat one of the STALL polish attempts."""
        best = (0, 0, 0, 0, 10.)
        worse = (0, 0, 0, 0, 12.)
        suspects = [dict(net=f"N{i}", open=False, length_mm=10.0, vias=0, ideal_mm=4.0, blocking_nets=[]) for i in range(5)]
        obs = lambda score, verdict: dict(results=[], parts=[], movable=[], suspects=suspects, score=score, best=best,
                                          history=[dict(edits=[dict(ok=True)], verdict=verdict, score=None)] if verdict else [])
        m = policies.Manager()
        calls = [m.act(obs(best, None))[0]]
        calls += [m.act(obs(worse, "kept"))[0] for _ in range(3)]   # 3 non-improving polish edits -> revert on the 3rd check
        self.assertEqual(calls, ["reroute_net", "reroute_net", "reroute_net", "revert"])
        self.assertEqual(m.act(obs(best, "reverted_to_best"))[0], "reroute_net")   # 4th polish edit still runs; drift is 0
        self.assertEqual((m.streak, m.drift, m.phase), (3, 0, "fast"))
        self.assertEqual(m.act(obs(worse, "kept"))[0], "revert")   # 4th miss ends fast and reverts the kept edit before escapes
        self.assertEqual((m.phase, m.act(obs(best, "reverted_to_best"))[0]), ("escape", "escalate"))

    def test_manager_fast_small_gains_do_not_reset_stall(self):
        """A 0.2 mm gain resets drift (so it isn't reverted) but must not reset STALL; a >=1.0 mm gain or higher-tier improvement does."""
        suspects = [dict(net=f"N{i}", open=False, length_mm=10.0, vias=0, ideal_mm=4.0, blocking_nets=[]) for i in range(6)]
        obs = lambda b, verdict: dict(results=[], parts=[], movable=[], suspects=suspects, score=b, best=b,
                                      history=[dict(edits=[dict(ok=True)], verdict=verdict, score=b)] if verdict else [])
        m = policies.Manager()
        self.assertEqual(m.act(obs((0, 0, 0, 0, 100.0), None))[0], "reroute_net")
        for i in range(3):
            b = (0, 0, 0, 0, 100.0 - 0.2 * (i + 1))   # 0.2 mm per edit: < MIN_GAIN (1.0 mm)
            self.assertEqual(m.act(obs(b, "best"))[0], "reroute_net")
            self.assertEqual((m.streak, m.drift), (i + 1, 0))
        self.assertEqual(m.act(obs((0, 0, 0, 0, 99.2), "best"))[0], "escalate")   # 4th small gain hits STALL -> escape (escalates with no movable parts)
        self.assertEqual((m.phase, m.streak, m.drift), ("escape", 4, 0))

    def test_manager_done_despite_old_errors(self):
        """Errors the board started with don't keep the Manager from stopping on a clean block."""
        clean = dict(results=[], parts=[], movable=[], history=[], best=(0, 0, 8, 0, 9.), score=(0, 0, 8, 0, 9.),
                     suspects=[dict(net="N", open=False, length_mm=5.0, vias=0, ideal_mm=4.5, blocking_nets=[])])
        m = policies.Manager()
        acts = [m.act(clean) for _ in range(2)]
        self.assertEqual(acts[0], ("reroute_net", {"net": "N"}))
        self.assertTrue(acts[1][0] == "escalate" and acts[1][1]["reason"].startswith("done"))

    def test_loop_reverts_when_the_policy_asks(self):
        empty = {"violations": [], "unconnected_items": []}
        scores = iter([(0, 0, 0, 0, 10), (0, 0, 0, 0, 12)])

        class EditThenRevert:
            name, n = "x", 0

            def act(self, obs):
                self.n += 1
                return ("edit", {}) if self.n == 1 else ("submit", {}) if self.n == 2 else ("revert", {}) if self.n == 3 else ("escalate", {})

        def edit(tools, name, args):
            tools.pcb.write_text(tools.pcb.read_text() + " ")
            return {"changed": True}
        with mock.patch.object(loop, "score", lambda *_: next(scores, (0, 0, 0, 0, 10))), mock.patch.object(loop, "drc", lambda *a, **k: empty), \
                mock.patch.object(Tools, "_drc", lambda *_: empty), mock.patch.object(Tools, "call", edit):
            loop.Harness(self.src, self.dir / "run", loop.Limits(max_non_improving=99)).run(EditThenRevert())
        verdicts = [json.loads(l).get("verdict") for l in (self.dir / "run/log.jsonl").read_text().splitlines() if '"verdict"' in l]
        self.assertEqual(verdicts[:2], ["kept", "reverted_to_best"])
        self.assertEqual((self.dir / "run/work/b.kicad_pcb").read_text(), BOARD)   # the worse edit is gone

    def test_errors_count_from_an_earlier_board(self):
        """The critic's later rounds start from a routed board: an error it already added must not become part of the baseline."""
        bad, clean = ({"violations": v, "unconnected_items": []} for v in ([dict(type="clearance", severity="error", items=[])], []))
        stop = types.SimpleNamespace(name="x", act=lambda obs: ("escalate", {}))
        for start, added in ((None, 0), (clean, 1)):
            with mock.patch.object(loop, "drc", lambda *a, **k: bad), mock.patch.object(Tools, "_drc", lambda *_: bad):
                r = loop.Harness(self.src, self.dir / f"run{added}", spec=Spec(), start_drc=start).run(stop)
            self.assertEqual((r["start"][0], r["best"][0]), (added, added))

    def test_mover_batches_then_falls_back(self):
        """Parts go together in one place_group; after a batch that added errors, one at a time. A target pad never belongs to a part in the batch."""
        c = lambda pad, mm: [dict(net="N" + pad, pins=2, nearest=pad, mm=mm)]
        parts = [dict(ref="R1", connects=c("U1.1", 9.0)), dict(ref="R2", connects=c("R1.2", 8.0)), dict(ref="R3", connects=c("U1.3", 5.0))]
        obs = dict(results=[], parts=parts, history=[], score=(0, 0, 0, 0, 9.), best=(0, 0, 0, 0, 9.))
        p = policies.Mover()
        self.assertEqual(p.act(obs), ("place_group", {"moves": [{"ref": "R1", "pad": "U1.1"}, {"ref": "R3", "pad": "U1.3"}]}))
        added = {**obs, "score": (6, 0, 6, 0, 9.), "history": [dict(edits=[dict(ok=True)], verdict="kept", score=None)]}
        self.assertEqual([p.act(added)[0], *(p.act(obs) for _ in range(2))],
                         ["place_near", ("place_near", {"ref": "R2", "pad": "R1.2"}), ("place_near", {"ref": "R3", "pad": "U1.3"})])
        p = policies.Mover()
        p.act(obs)
        more_open = {**obs, "score": (0, 2, 0, 0, 9.), "history": [dict(edits=[dict(ok=True)], verdict="kept", score=None)]}
        self.assertEqual(p.act(more_open)[0], "place_near")   # a batch that left more open connections: one at a time

    def test_mover_places_a_part_whose_hint_failed(self):
        p = policies.Mover()
        part = dict(ref="C1", connects=[dict(mm=9.0, pins=2, nearest="J1.1")])
        obs = dict(results=[], parts=[part], hints=[dict(ref="C1", near="C2.1", side="W")], history=[])
        self.assertEqual(p.act(obs)[1].get("side"), "W")
        failed = dict(edits=[dict(tool="place_near", args={}, ok=False)], verdict="no_change", score=None)
        self.assertEqual(p.act({**obs, "history": [failed]}), ("place_near", {"ref": "C1", "pad": "J1.1"}))

    def test_route_first_and_macro_hints(self):
        """route_first goes to the router ahead of the order asked for; macro_hints are Mover's first moves, with their side."""
        seen = []
        t = Tools(self.src, Spec(route_first=["X(1)"]))
        with mock.patch.object(Tools, "_run", lambda self_, s, script, *args: seen.append(args[args.index("--nets") + 1:])):
            try:
                t.call("reroute_nets", {"nets": ["SIG", "X(1)"]})
            except Rejected:
                pass   # the fake router lays nothing
        order = [n for a in seen for n in a if n in ("SIG", "X(1)")]
        self.assertEqual(order[:2], ["X(1)", "SIG"])
        seen.clear()   # one call with nets of different widths: route_first still beats the wider-first rule
        with mock.patch.object(Tools, "_run", lambda self_, s, script, *args: seen.append(args[args.index("--nets") + 1:])), t._scratch() as s:
            self.assertNotEqual(t._width("SIG"), t._width("X(1)"))
            t._route(s, ["SIG", "X(1)"])
        self.assertEqual([a[0] for a in seen], ["X(1)", "SIG"])
        self.assertRaises(ValueError, Spec(route_first=["NOPE"]).check, t.board, t.classes)
        self.assertRaises(ValueError, Spec(macro_hints=[{"ref": "C1", "near": "NOPE.1"}]).check, t.board, t.classes)
        self.assertRaises(ValueError, Spec(macro_hints=[{"ref": "C1", "near": "C2.1", "side": "NE"}]).check, t.board, t.classes)
        Spec(macro_hints=[{"ref": "C1", "near": "C2.1", "side": "W"}]).check(t.board, t.classes)
        far = dict(ref="R1", connects=[dict(mm=9.0, pins=2, nearest="J1.1")])
        p = policies.Mover()
        obs = dict(results=[], parts=[far], hints=[dict(ref="C1", near="C2.1", side="W")])
        self.assertEqual([p.act(obs), p.act(obs)], [("place_near", {"ref": "C1", "pad": "C2.1", "side": "W"}), ("place_near", {"ref": "R1", "pad": "J1.1"})])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.src = self.dir / "src"
        self.src.mkdir()
        (self.src / "b.kicad_pcb").write_text(BOARD)
        (self.src / "b.kicad_pro").write_text("{}")

    def test_board(self):
        b = Board(self.src / "b.kicad_pcb")
        self.assertEqual(b.zone_nets, {"GND"})                      # the teardrop does not make SIG a zone net
        self.assertEqual(evaluate.routing_cost(b), 20.0)            # GND track and via cost nothing
        self.assertAlmostEqual(ideal_length(b.pads["SIG"]), 10)
        self.assertEqual({c.kind for c in b.local_zone_copper("C1")}, {"segment", "via"})
        self.assertEqual(len(b.local_zone_copper("C1")), 2)
        gone = {c.points for c in b.local_zone_copper("C2")}
        self.assertNotIn(((15.0, 0.0), (21.0, 0.0)), gone)          # this one touches J1's pad
        self.assertIn(((15.0, 0.0), (21.0, 0.0)), {c.points for c in b.local_zone_copper("C2", "J1")})   # and serves nobody once both move

    def test_snapshot_is_exact(self):
        copy_project(self.src, self.dir / "work")
        s, before = Snapshots(self.dir / "work", self.dir / "snaps"), fingerprint(self.dir / "work")
        name = s.save()
        (self.dir / "work/b.kicad_pro").write_text('{"changed": 1}')
        (self.dir / "work/extra.kicad_dru").write_text("x")
        s.restore(name)
        self.assertEqual(fingerprint(self.dir / "work"), before)

    def test_rejections_leave_the_board_alone(self):
        t, before = Tools(self.src), fingerprint(self.src)
        for name, args in (("rip_up_nets", {"nets": ["GND"]}), ("rip_up_nets", {"nets": ["SIG2"]}), ("rip_up_nets", {"nets": ["NOPE"]}),
                           ("move_component", {"ref": "J1", "dx": 1, "dy": 0}), ("reroute_net", {"net": "SIG", "layer_costs": {"No.Cu": 1}}),
                           ("reroute_net", {"wrong": 1}), ("format_disk", {})):
            with self.assertRaises(Rejected, msg=name):
                t.call(name, args)
        scoped = Tools(self.src, Spec(Scope(allowed_nets=["SIG2"])))
        with self.assertRaises(Rejected):
            scoped.call("rip_up_nets", {"nets": ["SIG"]})
        self.assertEqual(fingerprint(self.src), before)
        with self.assertRaises(ValueError):
            Scope(allowed_nets=["SIG"], allowed_bbox=[0, -5, 5, 5]).check(t.board)
        self.assertTrue(t.call("rip_up_nets", {"nets": ["SIG"]})["changed"])
        self.assertEqual(Board(self.src / "b.kicad_pcb").length("SIG"), 0)

    def test_narrowed_trace_is_rejected(self):
        t = Tools(self.src)
        for width, ok in ((0.1, False), (0.19, True)):
            with t._scratch() as s:
                s.write(s.board.text.replace("(end 9 0) (width 0.2)", f"(end 9 0) (width {width})"))
                if ok:
                    t._accept(s, {"SIG"})
                else:
                    self.assertRaisesRegex(Rejected, "narrowed", t._accept, s, {"SIG"})

        self.assertTrue(too_narrow((.3, .3, .3), (.28, .3, .1)))    # a long thin stretch hidden by the average
        self.assertFalse(too_narrow((.24, .2, .2), (.2, .2, .2)))

    def test_width_rule(self):
        """SIG joins C1.1 at x = -1 and C2.1 at x = 9."""
        rule = NetWidth(["SIG"], .5, .2, 2)
        seg = lambda x1, y1, x2, y2, w, layer="F.Cu": f'(segment (start {x1} {y1}) (end {x2} {y2}) (width {w}) (layer "{layer}") (net "SIG"))'
        base = BOARD.replace(track("SIG", -1, 0, 9, 0), "@")

        def found(*tracks, rule=rule, board=base):
            (self.src / "w.txt").write_text(board.replace("@", "".join(tracks)))
            return [v[1] for v in rule.violations(Board(self.src / "w.txt"), "SIG")]
        self.assertEqual(found(seg(-1, 0, 9, 0, .5)), [])
        self.assertEqual(found(seg(-1, 0, 7.5, 0, .5), seg(7.5, 0, 9, 0, .2)), [])                         # a short neck at C2.1
        self.assertEqual(len(found(seg(-1, 0, 1, 0, .2), seg(1, 0, 7, 0, .5), seg(7, 0, 9, 0, .2))), 0)     # two necks are not added up
        self.assertIn("6.0 mm long", found(seg(-1, 0, 3, 0, .5), seg(3, 0, 6, 0, .3), seg(6, 0, 9, 0, .2))[0])   # but one in two widths is
        self.assertIn("narrows to 0.15", found(seg(-1, 0, 8, 0, .5), seg(8, 0, 9, 0, .15))[0])
        self.assertIn("does not end at a pad", found(seg(-1, 0, 3, 0, .5), seg(3, 0, 4, 0, .3), seg(4, 0, 9, 0, .5))[0])
        # A long thin branch from the joint of two wide tracks to a sense pad, then the same branch made into a through path.
        sense = base.replace("(kicad_pcb ", "(kicad_pcb " + part("U5", 5, "SIG", "Y").replace("(at 5 0)", "(at 5 8)"))
        main, branch = (seg(-1, 0, 4, 0, .5), seg(4, 0, 9, 0, .5)), seg(4, 0, 4, 8, .2)
        free = NetWidth(["SIG"], .5, .2, 2, ["U5.1"])
        self.assertEqual(len(found(*main, branch, board=sense)), 1)
        self.assertEqual(found(*main, branch, board=sense, rule=free), [])
        self.assertEqual(len(found(*main, branch, seg(4, 8, 9, 0, .2), board=sense, rule=free)), 1)

    def test_spec_is_checked_before_any_edit(self):
        b, classes = Board(self.src / "b.kicad_pcb"), Classes(self.src / "b.kicad_pcb")
        good = dict(nets=["SIG"], min_width_mm=.5, neck_width_mm=.2, max_neck_mm=2)
        Spec(net_width=[NetWidth(**good)]).check(b, classes)
        for bad in (dict(nets=["NOPE"]), dict(nets=["SIG", "SIG"]), dict(neck_width_mm=.6), dict(exempt_pads=["J1.1"])):
            self.assertRaises(ValueError, Spec(net_width=[NetWidth(**{**good, **bad})]).check, b, classes)
        (self.src / "b.kicad_pcb").write_text(BOARD.replace('"SIG2"', '"VBAT"'))
        b = Board(self.src / "b.kicad_pcb")
        self.assertRaisesRegex(ValueError, "VBAT", Spec(declared=True).check, b, classes)
        waived = Spec(declared=True, no_width_rule=["VBAT"])
        self.assertRaisesRegex(ValueError, "minimum track width", waived.check, b, classes)   # nothing would limit it
        classes.board_min = .1
        waived.check(b, classes)
        f = self.dir / "spec.json"
        f.write_text('{"version": 1, "hard_constraints": {"separation": []}}')
        self.assertRaisesRegex(ValueError, "separation", Spec.load, f)

    def test_leftover_wide_piece_in_a_pad_is_thinned(self):
        wide = lambda *p: track("SIG", *p).replace("(width 0.2)", "(width 1)")
        (self.src / "b.kicad_pcb").write_text(BOARD.replace(track("SIG", -1, 0, 9, 0), wide(-1, 0, 9, 0) + wide(8.8, .2, 9, 0)))
        t = Tools(self.src)
        with t._scratch() as s:
            t._thin_ends(s, ["SIG"])
            self.assertEqual(sorted(c.size for c in s.board.copper if c.net == "SIG"), [.6, 1])   # only the piece that lies inside the pad

    def test_free_spots_stay_on_the_board_and_in_scope(self):
        edge = "".join(f'(gr_line (start {a} {b}) (end {c} {d}) (layer "Edge.Cuts"))' for a, b, c, d in ((-3, -2, 35, -2), (35, -2, 35, 9), (35, 9, -3, 9), (-3, 9, -3, -2)))
        (self.src / "b.kicad_pcb").write_text(BOARD[:-1] + edge + ")")
        t = Tools(self.src)
        find = lambda scope: _free_spots(t.board, "R1", (25, -2.5), 0, 7, {"SIG2", "X(1)"}, t.classes, scope)
        self.assertTrue(find(Scope()) and all(y > -1.7 for _, y in find(Scope())))
        self.assertTrue(all(y >= 4 for _, y in find(Scope(allowed_bbox=[-3, 4, 35, 9]))))
        near = min(y for _, y in find(Scope()))
        t.classes.edge = 1.0   # the project's min_copper_edge_clearance, as on hat (0.3)
        self.assertGreaterEqual(min(y for _, y in find(Scope())), near + .75)

    def test_scripted_finishes_open_nets_first(self):
        row = lambda net, open, vias=0: dict(net=net, open=open, vias=vias, pads=2, ideal_mm=5.0, blocking_nets=["B"])
        obs = dict(results=[], suspects=[row("O", True, 2), row("V", False, 2), row("L", False, 0)], best=(1, 0, 0, 9.))
        p = policies.Scripted()
        first = [
            ("reroute_net", {"net": "O"}),
            ("reroute_nets", {"nets": ["O", "B"]}),
            ("reroute_net", {"net": "V"}),
            ("reroute_nets", {"nets": ["V", "B"], "via_cost": 30}),
        ]
        rest = [
            ("reroute_net", {"net": "V", "via_cost": 30}),
            ("reroute_net", {"net": "L"}),
            ("reroute_nets", {"nets": ["V", "B"]}),
            ("reroute_nets", {"nets": ["L", "B"]}),
        ]
        self.assertEqual([p.act(obs) for _ in first], first)
        shorter = {**obs, "best": (1, 0, 0, 8.)}   # what failed waits until everything else has been tried, and the open net is not tried again
        self.assertEqual([p.act(shorter) for _ in range(6)], rest + first[2:])
        self.assertEqual(p.act({**obs, "best": (0, 0, 0, 8.)}), ("reroute_net", {"net": "O"}))   # better in more than length: all of it again, at once
        self.assertEqual([p.act({**obs, "best": (0, 0, 0, 8.)})[0] for _ in range(8)][-1], "escalate")   # and no second round without a better board

    def test_scripted_via_polish_ordering(self):
        """triage includes pads; Scripted polishes short high-via non-rails blockers-first, and shared rails last with few-vias first."""
        rows = evaluate.triage(Board(self.src / "b.kicad_pcb"))
        self.assertEqual({r["net"]: r["pads"] for r in rows}, {"SIG": 2, "SIG2": 2})
        suspects = [
            dict(net="RAIL", open=False, vias=4, pads=6, ideal_mm=8.0, blocking_nets=["B"]),
            dict(net="LONG", open=False, vias=1, pads=2, ideal_mm=12.0, blocking_nets=["B"]),
            dict(net="SHORT", open=False, vias=2, pads=2, ideal_mm=4.0, blocking_nets=["B"]),
        ]
        suspects[1]["excess_mm"] = 40   # a detour: its plain reroute comes before all others
        obs = dict(results=[], suspects=suspects, best=(0, 0, 0, 20.0))
        p = policies.Scripted()
        self.assertEqual([p.act(obs) for _ in range(7)], [
            ("reroute_net", {"net": "LONG"}),
            ("reroute_nets", {"nets": ["SHORT", "B"], "via_cost": 30}),
            ("reroute_net", {"net": "SHORT", "via_cost": 30}),
            ("reroute_nets", {"nets": ["LONG", "B"], "via_cost": 30}),
            ("reroute_net", {"net": "LONG", "via_cost": 30}),
            ("reroute_net", {"net": "RAIL", "via_cost": 30}),
            ("reroute_nets", {"nets": ["RAIL", "B"], "via_cost": 30}),
        ])

    def test_pair_rule(self):
        """Two 10 mm tracks, 0.2 mm wide with a 0.2 mm gap."""
        nets = lambda s: s.replace('"SIG"', '"D_P"').replace('"SIG2"', '"D_N"')
        bare = nets(BOARD.replace(track("SIG", -1, 0, 9, 0), "@").replace(track("SIG2", 19, 0, 29, 0, locked="(locked yes)"), ""))
        rule = DiffPair("D_P", "D_N", .2, .2, .5, 1)

        def found(*tracks, via=""):
            (self.src / "b.kicad_pcb").write_text(bare.replace("@", "".join(tracks) + via))
            return [v[1] for v in rule.violations(Board(self.src / "b.kicad_pcb"))]
        p = track("D_P", 0, 0, 10, 0)
        self.assertEqual(found(), [])
        self.assertEqual(found(p, track("D_N", 0, .4, 10, .4)), [])
        self.assertIn("gap for 10.0 mm", found(p, track("D_N", 0, .6, 10, .6))[0])
        self.assertIn("gap for 10.0 mm", found(p, track("D_N", 0, .4, 10, .4).replace("F.Cu", "B.Cu"))[0])
        self.assertIn("differs in length by 0.80", found(p, track("D_N", 0, .4, 9.2, .4))[0])   # the far end is within the allowance
        self.assertEqual(len(found(p)), 2)                                                       # one side missing
        via = '(via (at 5 0) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "D_P"))'
        self.assertIn("by 1.60 mm", found(p, track("D_N", 0, .4, 10, .4), via=via)[0])
        found(p, track("D_N", 0, .4, 10, .4))
        b, classes = Board(self.src / "b.kicad_pcb"), Classes(self.src / "b.kicad_pcb")
        self.assertRaisesRegex(ValueError, "D_N", Spec(declared=True).check, b, classes)
        Spec(declared=True, no_pair_rule=["D_P"]).check(b, classes)
        Spec(declared=True, diff_pair=[rule]).check(b, classes)
        self.assertRaises(ValueError, Spec(diff_pair=[DiffPair("D_P", "NOPE", .2, .2, 1, 1)]).check, b, classes)
        (self.src / "b.kicad_pro").write_text('{"net_settings": {"classes": [{"name": "Default", "clearance": 0.25}]}}')
        self.assertRaisesRegex(ValueError, "clearance", Spec(diff_pair=[rule]).check, b, Classes(self.src / "b.kicad_pcb"))
        (self.src / "b.kicad_pro").write_text("{}")
        odd = Spec(diff_pair=[DiffPair("D_P", "X(1)", .2, .2, 1, 1)])   # a rule beats the name
        self.assertEqual([odd.partner(b, n) for n in ("D_P", "X(1)", "D_N")], ["X(1)", "D_P", None])
        self.assertTrue(Tools(self.src, Spec(diff_pair=[rule])).call("rip_up_nets", {"nets": ["D_P"]})["changed"])
        self.assertEqual(Board(self.src / "b.kicad_pcb").length("D_N"), 0)   # both halves go together

    def test_edit_may_not_break_a_width_rule(self):
        t = Tools(self.src, Spec(net_width=[NetWidth(["SIG"], .2, .1, 2)]))
        with t._scratch() as s:   # about 6% narrower on average, so only the rule can catch it
            s.write(s.board.text.replace(track("SIG", -1, 0, 9, 0), track("SIG", -1, 0, 6, 0) + track("SIG", 6, 0, 9, 0).replace("0.2", "0.16")))
            self.assertRaisesRegex(Rejected, "3.0 mm long", t._accept, s, {"SIG"})

    def test_local_task(self):
        """The goal, nets, parts and problems shown are those of the assigned area."""
        (self.dir / "spec.json").write_text(json.dumps(dict(version=1, goal="Shorten SIG.",
                                                            scope=dict(allowed_nets=["SIG"], allowed_refs=[], allowed_bbox=[-3, -3, 13, 3]))))
        spec = Spec.load(self.dir / "spec.json")
        row = lambda x: {"type": "clearance", "severity": "error", "items": [{"description": f"at {x}", "pos": {"x": x, "y": 0}}]}
        d = {"violations": [row(5), row(25)], "unconnected_items": []}
        seen = []

        class Rip:
            name = "rip"

            def act(self, obs):
                seen.append(obs)
                return ("submit", {}) if obs["results"] else ("rip_up_nets", {"nets": ["SIG"]})
        with mock.patch.object(loop, "drc", lambda *a, **k: d), mock.patch.object(Tools, "_drc", lambda *_: d):
            r = loop.Harness(self.src, self.dir / "run", loop.Limits(transactions=1), spec).run(Rip())
        self.assertEqual((r["best"][-1], seen[0]["goal"]), (10.0, "Shorten SIG."))
        self.assertEqual(seen[0]["parts"], [])
        self.assertEqual((seen[0]["problems"], seen[0]["nets"], seen[0]["movable"]), (["2 DRC errors were there from the start"], ["SIG"], []))

    def test_problems(self):
        """Every open connection is listed wherever it is, a split pour names its piece, and only errors the run added are spelled out."""
        item = lambda text, x: {"description": text, "pos": {"x": x, "y": 0}}
        error = lambda *items: {"type": "clearance", "severity": "error", "items": items}
        was, gnd = error(item("Track [A] on F.Cu, length 1.0000 mm", 5), item("Pad 1 [B] of U1 on F.Cu", 5)), item("Zone 'G' [GND] on F.Cu and B.Cu, priority 0", 100)
        now = error(item("Track [A] on F.Cu, length 2.0000 mm", 5), item("Pad 1 [B] of U1 on F.Cu", 5))
        d = dict(violations=[now, now], cut_off=["the piece on F.Cu at x 1.0 to 2.0, y 3.0 to 4.0"], unconnected_items=[
            {"items": [item("Track [/SW] on F.Cu, length 0.0515 mm", 1), item("Pad 2 [/SW] of C3 on F.Cu", 5)]}, {"items": [gnd, gnd]}])
        self.assertEqual(evaluate.problems(d, {"violations": [was]}), [
            "open: /SW: track on F.Cu at (1.0, 0.0) <-> C3.2 at (5.0, 0.0), 4.0 mm apart",
            "open: the GND pour is split: the piece on F.Cu at x 1.0 to 2.0, y 3.0 to 4.0 is cut off from the rest",
            "new clearance: Track [A] on F.Cu, length 2.0000 mm / Pad 1 [B] of U1 on F.Cu at (5.0, 0.0)",
            "1 DRC errors were there from the start"])
        far, near = Scope(allowed_nets=["X"], allowed_refs=["U9"]), Scope(allowed_nets=["X"], allowed_refs=["U2"])   # KiCad names another pad beside the same track
        track, pad = item("Track [A] on F.Cu, length 1.0000 mm", 5), lambda ref: item(f"Pad 1 [B] of {ref} on F.Cu", 6)
        other = lambda now, scope: evaluate.problems({"violations": now, "unconnected_items": []}, {"violations": [error(track, pad("U1"))]}, scope=scope)
        self.assertEqual(other([error(track, pad("U2"))], far), ["1 DRC errors were there from the start"])
        self.assertEqual(len(other([error(track, pad("U2"))], near)), 1)   # our own part is never excused
        self.assertIn("new clearance", other([error(track, pad("U2"))], near)[0])
        self.assertIn("new clearance", other([error(track, pad("U1")), error(track, pad("U2"))], far)[0])   # one more than before
        long = item("Track [A] on F.Cu, length 4.0000 mm", 9)   # two tracks of one net: each is matched with itself first
        self.assertEqual(evaluate.problems({"violations": [error(track, pad("U2")), error(long, pad("U2"))], "unconnected_items": []},
                                           {"violations": [error(long, pad("U2")), error(track, pad("U1"))]}, scope=far), ["2 DRC errors were there from the start"])
        fill = lambda *p: '(filled_polygon (layer "F.Cu") (pts ' + " ".join(f"(xy {x} {y})" for x, y in p) + "))"
        box = lambda x, w: fill((x, 1), (x + w, 1), (x + w, 3), (x, 3))
        (self.src / "b.kicad_pcb").write_text(BOARD.replace('(zone (net "GND") (layer "B.Cu"))', f'(zone (net "GND") (layer "F.Cu") {box(0, 2)} {box(4, 3)} {box(10, 20)})'))
        with mock.patch.object(evaluate, "drc", lambda *a, **k: None):   # the via at (1, 2) joins the first piece
            self.assertEqual(evaluate.cut_off(self.src / "b.kicad_pcb"), ["the piece on F.Cu at x 4.0 to 7.0, y 1.0 to 3.0"])

    def test_parts_and_mover(self):
        t = Tools(self.src, Spec(Scope(allowed_refs=["C2"])))
        parts = t.describe_parts()
        self.assertEqual(parts, [dict(ref="C2", at=[10.0, 0.0], angle=0.0, connects=[dict(net="SIG", pins=2, pin="1", pad=[9.0, 0.0], nearest="C1.1", at=[-1.0, 0.0], mm=10.0)])])
        act = policies.POLICIES["mover"]().act
        obs = dict(results=[], parts=parts, best=1, suspects=[])
        self.assertEqual(act(obs), ("place_near", {"ref": "C2", "pad": "C1.1"}))
        self.assertEqual(act(obs)[0], "escalate")           # every part placed, nothing left to route
        with mock.patch.object(Tools, "_pose", lambda self, ref, dx, dy, *_: (ref, dx, dy)):
            self.assertEqual(t.call("place_near", {"ref": "C2", "pad": "C1.1", "angle": 0}), ("C2", -10.0, 0.0))
            _, dx, dy = t.call("place_near", {"ref": "C2", "pad": "C1.1"})   # turned so that the part points away from C1
            self.assertEqual((round(dx, 3), round(dy, 3)), (-12.0, 0.0))
            self.assertEqual(t.call("place_at", {"ref": "C2", "x": 4, "y": 1}), ("C2", -6.0, 1.0))
            self.assertRaises(Rejected, t.call, "place_near", {"ref": "C2", "pad": "C2.1"})

    def test_reroute_order_and_overlaps(self):
        """Nets are routed in the order given, and a part on another net's track is noticed without KiCad."""
        t, routed, b = Tools(self.src), [], Board(self.src / "b.kicad_pcb")

        def route(_, s, nets, *options):
            routed.append((nets, options, [n for n in ("SIG",) if s.board.length(n)]))
            return False
        with mock.patch.object(Tools, "_route", route):
            with self.assertRaisesRegex(Rejected, "could not reconnect SIG"):   # a routed net left with no track at all
                t.call("reroute_nets", {"nets": ["X(1)", "SIG"], "via_cost": 20})
        how = ("--ordering", "original", "--via-cost", 200)
        self.assertEqual(routed, [(["X(1)"], how, []), (["SIG"], how, [])])   # SIG is ripped up before X(1) is routed
        self.assertRaises(Rejected, t.call, "reroute_nets", {"nets": ["GND"]})
        box = Pad("", "", "", 0, 0, 2, 1, 0, [])
        self.assertEqual([overlap(box, box._replace(x=x, angle=a)) for x, a in ((1.9, 0), (2.1, 0), (1.6, 90), (1.4, 90))], [True, False, False, True])
        self.assertEqual((_on_tracks(b, "C1", set(), t.classes), _on_tracks(b, "C1", {"SIG"}, t.classes)), (["SIG"], []))   # SIG runs over C1's GND pad

    def test_group_tools(self):
        """avoid_layer becomes a layer cost, a part about to move away frees its spot, and a 2-pin part on a rail turns its rail pad away from the target part."""
        t = Tools(self.src)
        b = Board(self.src / "b.kicad_pcb")
        self.assertNotIn((10.0, 0.0), _free_spots(b, "J1", (10, 0), 0, 0, set(), t.classes, t.scope))
        self.assertIn((10.0, 0.0), _free_spots(b, "J1", (10, 0), 0, 0, {"GND", "SIG", "SIG2"}, t.classes, t.scope, {"C2"}))
        rail = "(kicad_pcb " + "\n".join(['(layers\n  (0 "F.Cu" signal)\n  (2 "B.Cu" signal))', part("U1", 0, "A", "V"), part("R1", 10, "V", "A"),
                                          *[part(f"C{i}", 20 + 5 * i, "V", f"N{i}") for i in range(3)]]) + ")"
        (self.src / "b.kicad_pcb").write_text(rail)
        t = Tools(self.src)
        self.assertEqual(t._costs(None, None, "B.Cu"), ["--layers", "F.Cu", "B.Cu", "--layer-costs", 1, 10])
        dx, dy, turn = t._near("R1", "U1.1", None)   # R1's A pad lands on U1.1 at x = -1, its V pad at x = -3, away from U1
        self.assertEqual((round(dx, 3), round(dy, 3), turn), (-12.0, 0.0, 0))   # the old rule turned it 180°, onto U1.2 of the same rail

    def test_group_order(self):
        """A part that could go elsewhere is placed after the one that has only one spot, whatever order the moves were given in."""
        (self.src / "b.kicad_pcb").write_text("(kicad_pcb " + "\n".join(['(layers\n  (0 "F.Cu" signal)\n  (2 "B.Cu" signal))',
                                                                       part("A", 0, "P", "Q"), part("B", 40, "S", "T")]) + ")")
        t = Tools(self.src)
        a, b = ("A", 20, 0, 0, 7), ("B", -20, 0, 0, .5)   # both want x = 20; B may move only 0.5 mm
        self.assertEqual([m[0] for m in t._order(t.board, [a, b], set())], ["B", "A"])
        self.assertEqual([m[0] for m in t._order(t.board, [b, a], set())], ["B", "A"])
        free = ("B", -10, 0, 0, 1)   # no clash: the given order stays
        self.assertEqual([m[0] for m in t._order(t.board, [a, free], set())], ["A", "B"])

    def test_tap(self):
        """A zone pad left open gets a short track to its net's via nearby, or else its own via into a pour of the net on another layer;
        if the DRC still finds it open, nothing is added."""
        via = '(via (at -1 2) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "GND"))'
        pour = lambda layer, x0, x1: f'(zone (net "GND") (layer "{layer}") (polygon (pts (xy {x0} -5) (xy {x1} -5) (xy {x1} 5) (xy {x0} 5))))'
        two, four = '(layers\n  (0 "F.Cu" signal)\n  (2 "B.Cu" signal))', '(layers\n  (0 "F.Cu" signal)\n  (4 "In1.Cu" signal)\n  (6 "In2.Cu" signal)\n  (2 "B.Cu" signal))'
        joined, still = {"unconnected_items": [], "violations": []}, {"unconnected_items": [{"items": [{"description": "Pad 1 [GND] of U"}]}], "violations": []}
        wall = track("SIG", -3, 1, 0, 1)   # between the pad and the via at (-1, 2)
        for layers, extra, d, want in ((two, [via, pour("B.Cu", -5, 5)], joined, "track"),
                                       (two, [via, wall, pour("B.Cu", -5, 5)], joined, "via"),
                                       (four, [pour("In1.Cu", -5, -1.5)], joined, "via left"),   # the inner pour lies only left of x = -1.5
                                       (two, [wall, pour("F.Cu", -5, 5)], joined, None),         # no pour on another layer: no via
                                       (two, [via, pour("B.Cu", -5, 5)], still, None)):
            (self.src / "b.kicad_pcb").write_text("(kicad_pcb " + "\n".join([layers, part("U", 0, "GND", "SIG"), *extra]) + ")")
            t = Tools(self.src)
            with t._scratch() as s, mock.patch.object(Tools, "_drc", lambda _, at: still if any(c.size > 1 for c in at.board.copper) else d):
                ok = t._tap(s, "GND", "1", "U")
                new = [c for c in s.board.copper if c.net == "GND" and c.points != ((-1.0, 2.0),)]
                clean = s.board.without(new)
                for main, drawn in ((.4, .4), (5, .25)):   # as wide as most of the net, or the class width where that does not fit
                    s.write(clean)
                    with mock.patch.dict(t.widths, GND=(main, main, main)):
                        self.assertEqual(t._tap(s, "GND", "1", "U"), ok)
                    self.assertEqual({c.size for c in s.board.copper if c.net == "GND" and c.kind != "via"}, {drawn} if want else set())
            self.assertEqual(ok, bool(want), (layers[-30:], extra, want))
            if want == "track":   # straight down to the via at (-1, 2)
                self.assertEqual([(c.kind, c.points) for c in new], [("segment", ((-1.0, 0.0), (-1.0, 2.0)))])
            if want == "via":   # the SIG track at y = 1 is in the way, so a new via goes beside the pad instead
                self.assertEqual([c.kind for c in new], ["segment", "via"])
                self.assertLess(new[1].points[0][1], 1)
            if want == "via left":
                self.assertEqual([c.kind for c in new], ["segment", "via"])
                self.assertLess(new[1].points[0][0], -1.5)
            if not want:
                self.assertEqual(new, [])

    def test_taps_share_a_drc(self):
        """Three open pour pads: one DRC if all first choices hold; if one stays open only it, and a tap that ends on it, is done again; after a new error all are."""
        pour, u = '(zone (net "GND") (layer "B.Cu") (polygon (pts (xy -5 -5) (xy 25 -5) (xy 25 5) (xy -5 5))))', [("GND", "1", r) for r in ("U1", "U2", "U3")]
        layers = '(layers\n  (0 "F.Cu" signal)\n  (2 "B.Cu" signal))'
        (self.src / "b.kicad_pcb").write_text("(kicad_pcb " + "\n".join([layers, *(part(r, x, "GND", f"S{x}") for r, x in (("U1", 0), ("U2", 10), ("U3", 20))), pour]) + ")")
        t = Tools(self.src)

        def run(judge, pads=u):
            """The taps' ends per pad, the pads left open, and how many DRCs it took. `judge`: (pads open, errors) of a board with these taps on it."""
            seen = []

            def drc(at):
                seen.append(ends(at.board))
                open_, bad = judge(seen[-1], len(seen))
                return dict(unconnected_items=[dict(items=[dict(description=f"Pad 1 [GND] of {r} on F.Cu")]) for r in open_], violations=[dict(type=k, severity="error", items=[]) for k in bad])
            with t._scratch() as s, mock.patch.object(t, "_drc", drc):
                left = t._tap_all(s, pads)
                return ends(s.board), left, len(seen), s.board
        name = {-1: "U1", 9: "U2", 19: "U3"}
        ends = lambda b: {name[c.points[0][0]]: c.points[1] for c in b.copper if c.kind != "via"}
        untapped = lambda has: [r for r in name.values() if r not in has]
        one_by_one, left, drcs, board = {}, [], 0, None
        with t._scratch() as s, mock.patch.object(t, "_drc", lambda at: dict(unconnected_items=[], violations=[])):
            for p in u:
                self.assertTrue(t._tap(s, *p))
            one_by_one, copper = ends(s.board), s.board.counts()
        good = run(lambda has, n: (untapped(has), ["starved_thermal"]))   # thermals are not reconnected yet, so they do not count
        self.assertEqual((good[0], good[1], good[2], good[3].counts()), (one_by_one, [], 1, copper))   # the very copper _tap draws, for one DRC instead of three

        first = one_by_one["U2"]
        got = run(lambda has, n: (["U2"] if has.get("U2") == first else untapped(has), []))   # U2's first via lands in a gap of the fill
        self.assertEqual((got[1], got[2], [r for r in name.values() if got[0][r] != one_by_one[r]]), ([], 3, ["U2"]))   # the batch, U2's first choice again, its second
        got = run(lambda has, n: (["U2"], []))
        self.assertEqual((got[0], got[1]), ({r: one_by_one[r] for r in ("U1", "U3")}, [u[1]]))   # it cannot be joined: the others keep theirs

        got = run(lambda has, n: (untapped(has), ["clearance"] if len(has) == 3 and n == 1 else []))   # an error may belong to any of them
        self.assertEqual((got[0], got[1], got[2]), (one_by_one, [], 4))
        got = run(lambda has, n: ([], ["clearance"]))
        self.assertEqual((got[0], got[1]), ({}, u))   # nothing stays that broke a rule
        self.assertEqual(run(lambda has, n: ([], []), u[:1])[2], 1)   # a single pad goes straight to _tap

    def test_batched_taps_see_each_other(self):
        """A tap planned earlier in the batch is copper to the next: another net keeps clear of it, the same net may end on it, and then goes when it goes."""
        near = lambda ref, at, net: f'(footprint "x" (layer "F.Cu") (at {at}) (property "Reference" "{ref}") (pad "1" smd rect (at 0 0) (size .4 .4) (layers "F.Cu") (net "{net}")))'
        pours = "".join(f'(zone (net "{n}") (layer "B.Cu") (polygon (pts (xy -9 -9) (xy 9 -9) (xy 9 9) (xy -9 9))))' for n in ("GND", "VCC"))
        (self.src / "b.kicad_pro").write_text('{"net_settings": {"classes": [{"name": "Default", "clearance": 0.2, "track_width": 0.2}]}}')
        for net in ("VCC", "GND"):
            (self.src / "b.kicad_pcb").write_text('(kicad_pcb (layers\n  (0 "F.Cu" signal)\n  (2 "B.Cu" signal))\n' + near("C1", "0 0", "GND") + near("C2", "0.8 0.75", net) + pours + ")")
            t = Tools(self.src)
            pads, drcs = [("GND", "1", "C1"), (net, "1", "C2")], []
            with t._scratch() as s, mock.patch.object(t, "_drc", lambda at: drcs.append(1) or dict(violations=[], unconnected_items=[dict(items=[dict(description="Pad 1 [GND] of C1 on F.Cu")])])):
                planned = t._taps(s.board, *pads[1])
                alone, left = next(planned), t._tap_all(s, pads)
                tap = [c for c in s.board.copper if c.net == net]
            if net == "VCC":
                self.assertEqual((left, len(drcs)), ([pads[0]], 3))   # the batch, then C1's two choices
                self.assertNotEqual(tap[0].points, alone[0].points)    # its own first choice would have touched C1's tap
            else:
                self.assertEqual(left, [pads[0]])
                self.assertEqual([c.points for c in tap], [c.points for c in alone])   # done again without C1's via, it got its own
                self.assertEqual(len(drcs), 4)

    def same_as_reference(self, t, n, seed):
        """n random moves, turns, swaps and jumps: Search answers what _free_spots and a full recount of the moved board answer. How many were legal, by roomy."""
        s, rng, lay, home, legal = search.Search(t, t.scope.allowed_refs), random.Random(seed), {}, {}, collections.Counter()
        x0, y0, x1, y1 = s.box
        for i in range(n):
            (r, other), k = rng.sample(s.refs, 2), rng.random()
            lay, (at, turn), (to, tilt), moved = dict(lay), s.centre(lay, r), s.centre(lay, other), [r]
            if k < .5:
                s._set(lay, r, (at[0] + rng.gauss(0, 1), at[1] + rng.gauss(0, 1)), turn)
            elif k < .65:   # also a little past the edge of the box
                s._set(lay, r, (rng.uniform(x0 - 2, x1 + 2), rng.uniform(y0 - 2, y1 + 2)), turn)
            elif k < .8:
                s._set(lay, r, at, turn + rng.choice((90, 180, 270, 30)))
            elif k < .95:
                s._set(lay, r, to, turn)
                s._set(lay, other, at, tilt)
                moved.append(other)
            else:
                lay = {}
            for roomy in (True, False):
                spot = lambda q: bool(s._spot(lay, q, 0, roomy))   # _free_spots at radius 0
                self.assertEqual(s.legal(lay, moved, roomy), all(map(spot, moved)), (i, lay, moved, roomy))
                legal[roomy] += s.legal(lay, moved, roomy)
            m = search.moved(s.b, lay)
            whole = (evaluate.clean.placement_cost(m, s.refs, s.w, s.owners) + search.OPPOSITE_COST * sum(s.below(lay, q) for q in s.refs) + search.SPOKE_COST * s.starved(m))
            self.assertAlmostEqual(s.cost(lay), whole, delta=1e-9, msg=f"{i} {lay}")
            home = lay if s.legal(lay, moved) else home
            lay = lay if rng.random() < .3 else home   # most steps of an anneal go back
        return legal

    def test_search_matches_the_full_check(self):
        """legal() and cost() only look at what moved. Everything they know of: crossings, rows, supply pins, pours, the other side, keepouts, edges, courtyards,
        a net with two pads that stay (J4), and a clearance beyond the millimetre _free_spots looks (X)."""
        yard = lambda text, w, h: text[:-1] + f' (fp_rect (start {-w} {-h}) (end {w} {h}) (layer "F.CrtYd")))'
        chip = '(footprint "x" (layer "F.Cu") (at 10 4) (property "Reference" "U1") ' + " ".join(
            f'(pad "{i}" smd rect (at {x} {y}) (size .8 .4) (layers "F.Cu") (net "{n}"))' for i, (x, y, n) in enumerate(((-2, -1, "A"), (-2, 0, "B"), (-2, 1, "GND"), (2, -1, "VCC"), (2, 0, "C"), (2, 1, "GND")), 1)) + ")"
        under = '(footprint "x" (layer "B.Cu") (at 6 1) (property "Reference" "J2") (pad "1" smd rect (at 0 0) (size 2 1) (layers "B.Cu") (net "A")))'
        rail = "".join(part(f"C{k}", 60 + 5 * k, "VCC", "GND") for k in range(20, 24))
        plane = lambda n, l: f'(zone (net "{n}") (layer "{l}") (polygon (pts (xy -5 -10) (xy 40 -10) (xy 40 20) (xy -5 20))))'
        edge = "".join(f'(gr_line (start {a}) (end {b}) (layer "Edge.Cuts"))' for a, b in (("-4.2 -6.2", "32 -6.2"), ("32 -6.2", "32 18"), ("32 18", "-4.2 18"), ("-4.2 18", "-4.2 -6.2")))
        (self.src / "b.kicad_pcb").write_text('(kicad_pcb (layers (0 "F.Cu" signal) (2 "B.Cu" signal))\n' + "\n".join([
            yard(chip, 3, 2), *(yard(part(r, x, a, b), 1.6, .6) for r, x, a, b in (("C1", 0, "VCC", "GND"), ("R1", 5, "A", "B"), ("R2", 16, "C", "A"), ("C2", 21, "VCC", "GND"), ("R9", 26, "B", "E"))),
            part("J1", 30, "D", "D"), part("J3", 12, "D", "E").replace("(at 12 0)", "(at 12 10)"), part("J4", 20, "C", "C").replace("(at 20 0)", "(at 20 8)"),
            under, rail, track("X", 3, 6, 3, 9), plane("GND", "F.Cu"), plane("VCC", "B.Cu"), edge]) + ")")
        (self.src / "b.kicad_pro").write_text('{"net_settings": {"classes": [{"name": "Default", "clearance": 0.15}, {"name": "Wide", "clearance": 1.8}], "netclass_assignments": {"X": ["Wide"]}}}')
        for keepout, owners in (([], {}), ([[8, 8, 12, 11]], {"C1": "U1.4", "C2": "U1"})):
            t = Tools(self.src, Spec(Scope(["U1", "C1", "R1", "R2", "C2"], ["A", "B", "C"], place_bbox=[-5, -7, 28, 16], keepout=keepout), decouple=owners))
            legal = self.same_as_reference(t, 400, len(keepout))
            self.assertTrue(40 < legal[True] < legal[False] < 360, legal)   # both answers, and spots only the tighter check allows

    def test_search_matches_the_full_check_on_task_boards(self):
        """The same on the boards the engine works on; they are kept out of git, so elsewhere this is skipped."""
        tasks = Path(__file__).resolve().parent.parent / "runs/c5m/tasks/hand"
        if not tasks.exists():
            self.skipTest("no task boards here")
        for task, n in (("acoustic-power-c5", 60), ("camera-block", 150), ("tof-block", 150), ("monitor-block", 150)):
            for keepout in (False, True):
                spec = Spec.load(tasks / task / "spec.json")
                x0, y0, x1, y1 = spec.scope.place_bbox or spec.scope.allowed_bbox
                spec.scope.keepout = [[x0 + (x1 - x0) * .4, y0 + (y1 - y0) * .3, x0 + (x1 - x0) * .55, y0 + (y1 - y0) * .6]] * keepout
                with self.subTest(task=task, keepout=keepout):
                    self.assertGreater(self.same_as_reference(Tools(tasks / task / "board", spec), n, task)[False], 5)

    def test_mend(self):
        """KRT's route for a pad no tap could join: its items outside the area are dropped if the pad stays joined;
        if it removed pour copper, or the pad is open without the far items, the board stays as it was. Pad names match whole."""
        d = lambda *refs: {"unconnected_items": [{"items": [{"description": f"Pad 1 [GND] of {r} on F.Cu"}]} for r in refs], "violations": []}
        self.assertEqual((_open_pad(d("C15"), "GND", "1", "C1"), _open_pad(d("C1"), "GND", "1", "C1")), (False, True))
        near, far = track("GND", -1, 0, -1, 3), '(via (at 20 20) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "GND"))'
        old = '(via (at -3 3) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "GND"))'
        for adds, drops, after, open_, kept in (([near, far], False, d(), False, [near]),   # far via dropped, the rest kept
                                                 ([near], True, d(), True, []),             # pour copper removed: all undone
                                                 ([near, far], False, d("U"), True, [])):    # open without the far via: all undone
            (self.src / "b.kicad_pcb").write_text("(kicad_pcb " + "\n".join(['(layers\n  (0 "F.Cu" signal)\n  (2 "B.Cu" signal))', part("U", 0, "GND", "SIG"), old,
                                                                           '(zone (net "GND") (layer "B.Cu"))']) + ")")
            t = Tools(self.src, Spec(scope=Scope(allowed_bbox=[-5, -5, 5, 5])))

            def route(self, s, nets, *_):
                text = s.board.text.replace(old, "") if drops else s.board.text
                s.write(text[:text.rstrip().rfind(")")] + "\n".join(adds) + ")")
                return False
            with t._scratch() as s, mock.patch.object(Tools, "_route", route), mock.patch.object(Tools, "_drc", lambda _, at: after if near in at.board.text else d("U")):
                self.assertEqual(t._mend(s, [("GND", "1", "U")]), open_)
                gnd = sorted(c.points for c in s.board.copper if c.net == "GND")
            self.assertEqual(gnd, sorted([((-3.0, 3.0),)] + [((-1.0, 0.0), (-1.0, 3.0))] * len(kept)))

    def test_render(self):
        """The picture command runs, prints its legend and refuses unknown nets."""
        import contextlib, io
        from pcb_agent import render
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            render.main(str(self.src / "b.kicad_pcb"), str(self.dir / "x.png"), '{"target": "SIG", "blockers": ["GND"], "parts": ["C2"]}')
        self.assertIn("White edge = SIG", out.getvalue())
        self.assertIn("A, cyan edge = GND", out.getvalue())
        self.assertTrue((self.dir / "x.png").stat().st_size)
        self.assertRaisesRegex(SystemExit, "unknown nets", render.main, str(self.src / "b.kicad_pcb"), "x", '{"target": "NO"}')

    def test_placement_view(self):
        """No part's inside may look free, on either side; a part on the other side is an empty outline, but its drilled pins stay filled."""
        from PIL import Image
        from pcb_agent import render

        def chip(ref, x, layer, pads, yard=3):
            side = layer[0]
            return (f'(footprint "lib:x" (layer "{layer}") (at {x} 0) (property "Reference" "{ref}") (fp_text user "far" (at 90 90) (layer "{side}.Fab"))'
                    f'(fp_rect (start -{yard} -{yard}) (end {yard} {yard}) (layer "{side}.CrtYd")) (fp_rect (start -2 -2) (end 2 2) (layer "{side}.Fab")) {pads})')
        smd = lambda layer, *nets: "".join(f'(pad "{i}" smd rect (at {2 * i - 3} 1.5) (size 0.6 0.6) (layers "{layer}") (net "{n}"))' for i, n in enumerate(nets, 1))
        drilled = "".join(f'(pad "{i}" thru_hole circle (at {2 * i - 3} 0) (size 1 1) (layers "*.Cu") (net "N{i}"))' for i in (1, 2))
        (self.src / "b.kicad_pcb").write_text("(kicad_pcb " + "\n".join(['(layers (0 "F.Cu" signal) (2 "B.Cu" signal))', '(gr_rect (start -8 -8) (end 30 8) (layer "Edge.Cuts"))',
                                              chip("U1", 0, "F.Cu", smd("F.Cu", "A", "GND")), chip("R1", 8, "F.Cu", smd("F.Cu", "A", "GND")), chip("U2", 16, "B.Cu", smd("B.Cu", "B", "GND")),
                                              chip("J1", 24, "B.Cu", drilled), '(zone (net "GND") (layer "B.Cu"))']) + ")")
        b = Board(self.src / "b.kicad_pcb")
        self.assertEqual((b.bodies["U1"].w, b.yards["U1"].w), (4, 6))   # the text on the Fab layer does not count
        self.assertEqual([(n, p.ref, q.ref, mine) for n, p, q, mine in render.flylines(b, ["R1"])], [("A", "U1", "R1", True)])   # no line for the pour

        def colours(x, y, **o):
            legend = render.render_to_png(b, self.dir / "p.png", {"parts": ["R1"], "bbox": [-10, -10, 30, 10], "size": 800, **o})
            self.assertIn("x -10.0 to 30.0, y -20.0 to 20.0", legend)
            with Image.open(self.dir / "p.png") as im:
                k = (800 - 36) / 40
                u, v = round(36 + (x + 10) * k), round(36 + (y + 20) * k)
                return {im.getpixel((i, j)) for i in range(u - 8, u + 9) for j in range(v - 8, v + 9)}
        self.assertNotIn(render.FREE, colours(0, -1))      # body of a fixed part
        self.assertNotIn(render.FREE, colours(2.5, -2.5))  # its courtyard
        self.assertIn(render.FREE, colours(4, 4))
        self.assertEqual(colours(-9, -3), {render.OUTSIDE})
        self.assertEqual(colours(17.3, -1.3), {render.FREE})   # inside a part on the other side
        self.assertNotIn(render.FREE, colours(16, -1, active_layer="B.Cu"))
        self.assertIn(render.PAD, colours(23, 0))
        self.assertRaisesRegex(ValueError, "unknown active_layer", render.render_to_png, b, "x", {"parts": ["R1"], "active_layer": "In1.Cu"})
        self.assertRaisesRegex(ValueError, "unknown nets", render.render_to_png, b, "x", {"view": "copper"})
        self.assertEqual((render.sides(b, ["U1", "U2", "J1"]), render.sides(b, ["U1", "U2"]), render.sides(b, [])), (["B.Cu", "F.Cu"], ["F.Cu", "B.Cu"], ["F.Cu"]))
        self.assertEqual(render.pad_side(Pad("X", "1", "", 0, 0, 1, 1, 0, ["F&B.Cu"])), render.PAD)
        legend = lambda *box, **o: render.render_to_png(b, self.dir / "p.png", {"parts": ["R1"], "bbox": box, "fence": [-7, -7, 29, 7], **o})
        inner, whole = legend(-4, -4, 4, 4), legend(-10, -10, 30, 10)   # only what shows is explained
        for text in ("violet", "board edge", "Grey area", "Thin empty outline", "black hole"):
            self.assertNotIn(text, inner)
            self.assertIn(text, whole)
        self.assertIn("An empty yellow outline", legend(-10, -10, 30, 10, parts=["R1", "U2"]))

    def test_cleanliness(self):
        """A straight row costs nothing; an offset part, a crossing and a far capacitor do. The spec switches it on in the score."""
        from pcb_agent import clean

        def two(ref, x, y, a, z, turn=0):
            pads = "".join(f'(pad "{i}" smd rect (at {dx} 0 {turn}) (size 0.5 0.5) (layers "F.Cu") (net "{n}"))' for i, dx, n in ((1, -.5, a), (2, .5, z)))
            return f'(footprint "r" (layer "F.Cu") (at {x} {y} {turn}) (property "Reference" "{ref}") (fp_rect (start -0.9 -0.5) (end 0.9 0.5) (layer "F.CrtYd")) {pads})'
        chip = '(footprint "u" (layer "F.Cu") (at 0 0) (property "Reference" "U1") ' + "".join(
            f'(pad "{i}" smd rect (at {x} {y}) (size 0.3 0.3) (layers "F.Cu") (net "{n}"))' for i, (n, x, y) in enumerate((("A", -1, 0), ("B", -1, 1.2), ("VCC", 1, 0), ("GND", 1, 1)), 1)) + ")"

        def board(*parts):
            (self.src / "b.kicad_pcb").write_text("(kicad_pcb " + "\n".join(['(layers (0 "F.Cu" signal))', chip, *parts, '(zone (net "GND") (layer "F.Cu"))', '(zone (net "VCC") (layer "F.Cu"))']) + ")")
            return Board(self.src / "b.kicad_pcb")
        row = [two("R1", -4, 0, "GND", "A"), two("R2", -4, 1.2, "GND", "B"), two("C1", 3, 0, "VCC", "GND")]
        tidy, refs = board(*row), ["R1", "R2", "C1"]
        self.assertEqual(clean.terms(tidy, refs), {"crossings": 0, "out_of_line": 0, "stray_mm": 1.5})
        self.assertEqual(clean.terms(board(two("R1", -4.4, 0, "GND", "A"), *row[1:]), refs)["out_of_line"], 2)     # both of them, seen from each other
        self.assertEqual(clean.terms(board(two("R1", -4.04, 0, "GND", "A"), *row[1:]), refs)["out_of_line"], 0)    # within the slack
        self.assertEqual(clean.terms(board(two("R1", -4, 1.2, "GND", "A"), two("R2", -4, 0, "GND", "B"), row[2]), refs)["crossings"], 1)
        self.assertEqual(clean.terms(board(*row[:2], two("C1", 8, 0, "VCC", "GND")), refs)["stray_mm"], 6.5)
        empty = dict(unconnected_items=[], violations=[])
        spec = Spec(scope=Scope(allowed_refs=refs))
        self.assertEqual(evaluate.score(tidy, empty, spec)[-1], 0)
        spec.cleanliness = True
        self.assertEqual(evaluate.score(tidy, empty, spec)[-1], round(clean.penalty(tidy, refs), 1))

    def test_blockers(self):
        t = Tools(self.src)
        self.assertEqual(t.blockers("SIG"), ["pad C1.2", "track of GND", "via of GND"][:2])   # SIG runs along y = 0 past C1.2; the via is 2 mm away
        self.assertEqual(t.blockers("X(1)"), [])

    def test_zoom_limit(self):
        """Zooming costs no edit, stops after two pictures, never changes the tool list, and a bad request gets a reason."""
        m = model.Model("fake")
        crop = lambda *b: ("render_crop", {"target": "SIG", "bbox": list(b)})
        replies = iter([crop(0, 0, 9, 9), crop(5, 5, 0, 0), crop(0, 0, 9, 9), ("rip_up_nets", {"nets": ["SIG"]})])
        offered = []

        def ask():
            offered.append(m.zooms)
            return next(replies)

        def picture(obs, options, answer=False):
            m.messages.append({"role": "user", "content": [options]})
        obs = dict(results=[], goal="", bbox=[0, 0, 20, 20], nets=["SIG"], focus=[], pcb="x", score=(1,), best=(1,), edits_left=6, problems=[],
                   constraint_violations=[], suspects=[], history=[], parts=[], layers=["F.Cu"], movable=[])
        with mock.patch.object(m, "_ask", ask), mock.patch.object(m, "_picture", picture):
            self.assertEqual(m.act(obs)[0], "rip_up_nets")
        self.assertEqual(offered, [2, 1, 0, 0])
        self.assertIn("x0 < x1", json.dumps(m.messages))
        self.assertEqual((m.stats["zooms"], m.stats["refused_zooms"], m.stats["invalid_replies"]), (2, 1, 0))

    def test_model_is_scored_after_each_edit(self):
        """A change is scored at once, a move without routes waits, and a useless reroute gets a hint instead."""
        edit = lambda changed, tool="place_near", **args: dict(tool=tool, args=args, ok=True, changed=changed)
        obs = lambda r: dict(results=[r], suspects=[], edits_left=2)
        for r, asked in ((edit(True, ref="R1"), False), (edit(True, ref="R1", route=False), True), (edit(False, "reroute_nets", nets=["SIG"]), True)):
            m = model.Model("fake")
            with mock.patch.object(m, "_ask", lambda: ("abandon", {})):
                self.assertEqual(m.act(obs(r))[0], "abandon" if asked else "submit")
        self.assertIn("Try via_cost 30", m.messages[-1]["content"])
        self.assertNotIn("Try via_cost", model.said(edit(False, "reroute_nets", nets=["SIG"], via_cost=30))["hint"])
        self.assertIn("In the way of SIG: B. Reroute", model.said(edit(False, "reroute_nets", nets=["SIG", "A"]), [dict(net="SIG", blocking_nets=["A", "B"])])["hint"])

    def test_unrouted_moves_are_finished(self):
        """A transaction that ends on a move with route=false gets that part's nets routed, but not nets that have tracks by then."""
        empty, calls = {"violations": [], "unconnected_items": []}, []

        class Move:
            name = "move"

            def act(self, obs):
                return "place_at", {"route": False}

        def edit(tools, name, args):
            calls.append((name, args.get("nets")))
            if name == "place_at":
                tools.pcb.write_text(tools.board.without([c for c in tools.board.copper if c.net == "SIG"]))
                tools.reload()
                return {"changed": True, "maybe_open": ["SIG"]}
            raise Rejected("no way")   # must not stop the run
        with mock.patch.object(loop, "drc", lambda *a, **k: empty), mock.patch.object(Tools, "_drc", lambda *_: empty), mock.patch.object(Tools, "call", edit):
            loop.Harness(self.src, self.dir / "run", loop.Limits(max_edits=1, transactions=1)).run(Move())
        self.assertEqual(calls, [("place_at", None), ("reroute_nets", ["SIG"])])
        log = [json.loads(l) for l in (self.dir / "run" / "log.jsonl").read_text().splitlines()]
        self.assertEqual(log[-2]["verdict"], "finish_failed")   # the move is undone, not kept with SIG open
        calls.clear()
        with mock.patch.object(loop, "drc", lambda *a, **k: empty), mock.patch.object(Tools, "_drc", lambda *_: empty), \
                mock.patch.object(Tools, "call", lambda *a: calls.append(a[1]) or {"changed": True, "maybe_open": ["SIG"]}):
            loop.Harness(self.src, self.dir / "run2", loop.Limits(max_edits=1, transactions=1)).run(Move())
        self.assertEqual(calls, ["place_at"])   # SIG still has its tracks

    def test_failed_chain_of_moves_is_not_repeated(self):
        """rp2350-clock-near: the same two route=false moves failed three times. The second time, the last move is refused."""
        empty, calls = {"violations": [], "unconnected_items": []}, []

        class Chain:
            name = "chain"

            def act(self, obs):
                return ("place_at", {"n": len(obs["results"]), "route": False}) if len(obs["results"]) < 2 else ("submit", {})

        def edit(tools, name, args):
            calls.append((name, args.get("n")))
            if name == "place_at":
                tools.pcb.write_text(tools.board.without([c for c in tools.board.copper if c.net == "SIG"]) + " " * args["n"])
                tools.reload()
                return {"changed": True, "maybe_open": ["SIG"]}
            raise Rejected("no way")
        with mock.patch.object(loop, "drc", lambda *a, **k: empty), mock.patch.object(Tools, "_drc", lambda *_: empty), mock.patch.object(Tools, "call", edit):
            loop.Harness(self.src, self.dir / "run", loop.Limits(max_edits=2, transactions=2)).run(Chain())
        self.assertEqual(calls, [("place_at", 0), ("place_at", 1), ("reroute_nets", None), ("place_at", 0), ("reroute_nets", None)])

    def test_viewer_steps(self):
        """Each step points at its own board, also when it was undone, and the next one starts from the board the loop went back to."""
        edit = dict(type="edit", tool="place_near", args={"ref": "R1", "pad": "U1.2", "route": False}, result={"ok": True, "changed": True, "nets": {"A{slash}B": {"length_mm": [3, 0], "vias": [1, 0]}}})
        tx = lambda n, verdict, snap: dict(type="transaction", n=n, verdict=verdict, score=(0, 0, 0, 9), best=(0, 0, 0, 8), snapshot=snap)
        log = [dict(type="start", score=(0, 0, 0, 10)), edit, tx(1, "best", "0002"), tx(2, "kept", "0003"), tx(3, "no_change", "0003"), tx(4, "reverted_to_best", "0002"), tx(5, "kept", "0005"), dict(tx(6, "reverted_to_best", "0002"), score=None), tx(7, "kept", "0006"), edit]
        self.assertEqual([(s["verdict"], s["before"], s["after"]) for s in view.steps(log)],
                         [("best", "0001", "0002"), ("kept", "0002", "0003"), ("no_change", "0003", "0003"), ("reverted_to_best", "0003", "0004"), ("kept", "0002", "0005"),
                          ("reverted_to_best", "0005", "0002"), ("kept", "0002", "0006"), ("working", "0006", "work")])
        self.assertEqual(view.say(edit)["title"], "Move R1 next to U1.2, routing later")
        self.assertEqual(view.say({**edit, "result": {"ok": False, "reason": "no room"}})["state"], "refused")
        for run, snap in (("../..", "0001"), ("nope", "0001")):
            self.assertRaises(KeyError, view.folder, run, snap)

    def test_viewer_answers_only_to_allowed_names(self):
        with mock.patch.object(view.Handler, "hosts", view.Handler.hosts | {"box.example.ts.net"}):
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), view.Handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            for host, code in (("box.example.ts.net:8443", 200), ("evil.example.com", 403)):
                c = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                c.request("GET", "/", headers={"Host": host})
                self.assertEqual(c.getresponse().status, code, host)
                c.close()

    def test_useless_edit_is_remembered_among_others(self):
        empty, calls = {"violations": [], "unconnected_items": []}, []

        class Repeat:
            name = "repeat"

            def act(self, obs):
                return "edit", {"n": len(obs["results"]) % 2}

        def edit(tools, name, args):
            calls.append(args["n"])
            return {"changed": False}
        with mock.patch.object(loop, "drc", lambda *a, **k: empty), mock.patch.object(Tools, "_drc", lambda *_: empty), mock.patch.object(Tools, "call", edit):
            loop.Harness(self.src, self.dir / "run", loop.Limits(max_edits=3, transactions=3)).run(Repeat())
        self.assertEqual(calls, [0, 1])   # nine tries, two real ones

    def test_time_running_out_keeps_finished_edits(self):
        empty = {"violations": [], "unconnected_items": []}

        class Slow:
            name = "slow"

            def act(self, obs):
                time.sleep(.3 * bool(obs["results"]))
                return "rip_up_nets", {"nets": ["SIG"]}
        with mock.patch.object(loop, "drc", lambda *a, **k: empty), mock.patch.object(Tools, "_drc", lambda *_: empty):
            r = loop.Harness(self.src, self.dir / "run", loop.Limits(seconds=.25)).run(Slow())
        self.assertEqual((r["stop"], r["transactions"], r["best"][-1]), ("time", 1, 10.0))

    def test_report_uses_stored_net_names(self):
        self.assertEqual(evaluate.file_names("Pad 1 [A/B] of U1, [/A/B]", '(net "A{slash}B")'), "Pad 1 [A{slash}B] of U1, [/A/B]")

    def test_net_patterns(self):
        self.assertEqual([pattern(n) for n in ("Net-(U1-A)", "/D[0]", "-12V")], ["Net-(U1-A)", "/D[[]0]", "?12V"])

    def test_loop_keeps_best_and_reverts(self):
        """Scores are scripted: start 10, better, then three worse transactions that must revert to the best."""
        scores = iter([(0, 0, 0, 10), (0, 0, 0, 8), (1, 0, 0, 1), (0, 1, 0, 1), (0, 0, 0, 8), (0, 0, 0, 8)])
        empty = {"violations": [], "unconnected_items": []}

        class Nudge:
            name, n = "nudge", 0

            def act(self, obs):
                if obs["results"]:
                    return "submit", {}
                self.n += 1
                return "edit", {"n": self.n}

        def edit(tools, name, args):
            tools.pcb.write_text(tools.pcb.read_text() + " ")
            return {"changed": True}
        with mock.patch.object(loop, "score", lambda *_: next(scores)), mock.patch.object(loop, "drc", lambda *a, **k: empty), \
                mock.patch.object(Tools, "_drc", lambda *_: empty), mock.patch.object(Tools, "call", edit):
            h = loop.Harness(self.src, self.dir / "run", loop.Limits(transactions=4))
            r = h.run(Nudge())
        self.assertEqual(r["best"], (0, 0, 0, 8))
        verdicts = [l.split('"verdict": "')[1].split('"')[0] for l in (self.dir / "run/log.jsonl").read_text().splitlines() if "verdict" in l]
        self.assertEqual(verdicts, ["best", "kept", "kept", "reverted_to_best"])
        self.assertEqual((self.dir / "run/best/b.kicad_pcb").read_text(), BOARD + " ")   # exactly one edit

    def test_bad_arguments_are_rejected(self):
        t = Tools(self.src)
        for name, args in (("move_component", {"ref": "R1", "dx": float("nan"), "dy": 0}), ("move_component", {"ref": "R1", "dx": "1", "dy": 0}),
                           ("reroute_net", {"net": "SIG", "waypoints": [[1]]}), ("reroute_net", {"net": "SIG", "layer_costs": ["F.Cu"]}),
                           ("reroute_net", {"net": ["SIG"]}), ("reroute_net", {}), ("submit_all", {})):
            self.assertRaises(Rejected, t.call, name, args)
        self.assertTrue(t.call("rip_up_nets", {"nets": ["SIG"], "why": None})["changed"])   # null means "not given"

    def test_model_policy_against_a_fake_server(self):
        """Good calls, replies that are not tool calls, broken JSON and a server error, in one unattended run."""
        call = lambda name, args: (200, {"choices": [{"message": {"content": "", "tool_calls": [
            {"id": "c", "type": "function", "function": {"name": name, "arguments": args}}]}}], "usage": {"prompt_tokens": 5}})
        prose = (200, {"choices": [{"message": {"content": "I would reroute SIG."}}]})
        move = call("move_component", '{"ref": "J1", "dx": 1, "dy": 0}')   # J1 may not move
        replies = iter([prose, call("submit", "{}"), move, call("rip_up_nets", '{"nets": ["SIG"]}'),   # changes the board, so it is scored without a submit
                        call("rip_up_nets", "{nets"), (500, {}), prose, move, move, call("submit", "{}")])
        seen = []

        class Fake(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                code, body = next(replies)
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def log_message(self, *_):
                pass
        server = http.server.HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        empty = {"violations": [], "unconnected_items": []}
        with mock.patch.object(loop, "drc", lambda *a, **k: empty), mock.patch.object(Tools, "_drc", lambda *_: empty):
            r = loop.Harness(self.src, self.dir / "run", loop.Limits(transactions=3)).run(
                model.Model("fake", images=False, url=f"http://127.0.0.1:{server.server_port}/v1"))
        self.assertEqual((r["stop"], len(seen)), ("transactions", 10))
        first, then = seen[3]["messages"], seen[4]["messages"]
        self.assertEqual([m["role"] for m in first], ["system", "user", "user", "assistant", "tool", "assistant", "tool"])
        self.assertEqual(then[:len(first)], first)   # the conversation goes on, so the server can reuse it
        self.assertEqual([m["role"] for m in then[len(first):]], ["assistant", "tool", "user"])
        self.assertIn('"transaction": "best"', then[-2]["content"])   # the next transaction sees the outcome
        log = [json.loads(l) for l in (self.dir / "run/log.jsonl").read_text().splitlines()]
        self.assertEqual([x.get("invalid_replies", 0) for x in log if x["type"] == "transaction"], [1, 3, 0])
        why = [x["result"]["reason"] for x in log if x.get("tool") == "move_component"]
        self.assertEqual([w.startswith("already tried") for w in why], [False, False, True])   # only on an unchanged board


    def test_gemma_escape_against_a_fake_server(self):
        """A bad escape is answered and corrected; the next call starts afresh with what the first escape did; escalate ends it."""
        call = lambda name, args: (200, {"choices": [{"message": {"content": "", "tool_calls": [
            {"id": "c", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}}], "usage": {"prompt_tokens": 5}})
        moves = [{"ref": "R1", "pad": "U1.1", "side": "N"}, {"ref": "C1", "pad": "U1.2"}]
        replies = iter([call("escape", {"why": "x", "moves": [{"ref": "J1", "pad": "U1.1"}, {"ref": "R1", "pad": "U1.2"}]}),   # J1 may not move
                        call("escape", {"why": "untangle", "moves": moves}), call("escape", {"why": "again", "moves": moves[::-1]}),   # a repeat
                        call("escalate", {"diagnosis": "USB pair cannot couple"})])
        seen = []

        class Fake(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                code, body = next(replies)
                self.send_response(code)
                self.end_headers()
                self.wfile.write(json.dumps(body).encode())

            def log_message(self, *_):
                pass
        server = http.server.HTTPServer(("127.0.0.1", 0), Fake)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        obs = dict(goal="Fix the block.", nets=["SIG"], movable=["R1", "C1"], bbox=None, layers=["F.Cu"], score=(0, 1, 0, 0, 9.), best=(0, 1, 0, 0, 9.),
                   edits_left=3, problems=["open: SIG"], constraint_violations=[], crossings=[], focus=[], history=[],
                   suspects=[dict(net="SIG", open=True, length_mm=0.0, vias=0, ideal_mm=4.0, excess_mm=0.0, in_the_way=["track of GND"], blocking_parts=["C1"], blocking_nets=["GND"])],
                   parts=[dict(ref="C1", at=[1.0, 2.0], angle=0, connects=[dict(pin="1", net="+1V8", pins=14, nearest="U1.12", mm=2.1, pad=[1, 2], at=[0, 0])]),
                          dict(ref="R1", at=[3.0, 2.0], angle=0, connects=[dict(pin="1", net="+1V8", pins=14, nearest="U1.12", mm=1.0, pad=[3, 2], at=[0, 0]),
                                                                            dict(pin="2", net="/SDA", pins=2, nearest="U1.3", mm=1.5, pad=[3, 2], at=[3, 0])])])
        g = model.GemmaEscape(model.Model("fake", images=False, url=f"http://127.0.0.1:{server.server_port}/v1"))
        self.assertEqual(g.propose(obs), {"moves": moves})
        self.assertEqual(g.note, "untangle")   # the loop logs it
        self.assertIn("may not move", seen[1]["messages"][-1]["content"])
        done = dict(edits=[dict(tool="place_group", args={"moves": moves}, ok=True)], verdict="kept", score=(0, 3, 0, 0, 12.))
        self.assertEqual(g.propose({**obs, "history": [done]}), {"escalate": "USB pair cannot couple"})
        last = seen[2]["messages"]
        self.assertEqual([m["role"] for m in last], ["system", "user"])   # a fresh conversation
        self.assertIn("scored [0, 3, 0, 0, 12.0] against best [0, 1, 0, 0, 9.0]; undone", last[1]["content"])   # how far off it went
        text = seen[0]["messages"][1]["content"]
        self.assertTrue(text.index("Worst net: SIG (OPEN)") < text.index("Parts"))   # what is stuck comes first
        self.assertIn("Movable parts in its way: C1", text)
        self.assertIn("C1 (1.0,2.0) 0°; 1: +1V8 (rail) -> U1.12 2.1", text)   # a decoupling cap's rail pin names a pad to move next to
        self.assertIn("R1 (3.0,2.0) 0°; 2: /SDA -> U1.3 1.5 N; 1: +1V8 (rail)\n", text)   # a pull-up: signal first, no rail pad to pile onto
        crowd = [{"ref": r, "pad": "U1.3"} for r in ("R1", "C1", "R2")]
        self.assertIn("same pad", g._check({"moves": crowd}, {**obs, "movable": ["R1", "C1", "R2"]}))
        self.assertNotIn("Edits left", text)
        self.assertIn("Router refusals so far (times):\n- 3x could not route", model.escape_state({**obs, "refusals": {"could not route the pair": 3}}))
        self.assertIn("already tried", seen[3]["messages"][-1]["content"])   # the repeat is refused before it costs an escape
        self.assertEqual([t["function"]["name"] for t in seen[2]["tools"]], ["escape", "escalate"])
        m = policies.Manager(escape=mock.Mock(name="x", propose=lambda o: {"escalate": "USB pair cannot couple"}))
        m.phase = "escape"
        self.assertEqual(m.act({**obs, "results": []})[1]["reason"].split(": ", 1)[1], "USB pair cannot couple")   # the Manager passes the diagnosis on

    def test_decoupling_cap_orientation_in_near(self):
        """A 2-pin decoupling cap (+1V8 shared rail with >4 pads + GND zone net) points its GND pad away from the target chip."""
        u5 = ('(footprint "x" (layer "F.Cu") (at 0 0) (property "Reference" "U5") '
              '(pad "1" smd rect (at -1 0) (size 0.6 0.6) (layers "F.Cu") (net "+1V8")) '
              '(pad "2" smd rect (at 1 0) (size 0.6 0.6) (layers "F.Cu") (net "SIG")))')
        board = "(kicad_pcb " + "\n".join([
            '(layers\n  (0 "F.Cu" signal)\n  (2 "B.Cu" signal))',
            u5,
            part("C15", 10, "+1V8", "GND"),
            *[part(f"U{i}", 20 + 5 * i, "+1V8", f"N{i}") for i in range(6, 10)],
            '(zone (net "GND") (layer "B.Cu"))',
        ]) + ")"
        (self.src / "b.kicad_pcb").write_text(board)
        t = Tools(self.src)
        # Placed at U5.1 (+1V8 at x=-1): C15.1 (+1V8) lands at x=-1, C15.2 (GND) turns to x=-3 (away from U5 at x=0).
        dx, dy, turn = t._near("C15", "U5.1", None)
        self.assertEqual((round(dx, 3), round(dy, 3), turn % 360), (-12.0, 0.0, 180))
        # Placed at U5.2 (non-+1V8 pad at x=1): centre lands at x=1, C15.2 (GND) points away to x=2 (turn=0).
        dx, dy, turn = t._near("C15", "U5.2", None)
        self.assertEqual((round(dx, 3), round(dy, 3), turn % 360), (-9.0, 0.0, 0))

    def test_side_in_free_spots_place_near_and_place_group(self):
        """Directional side biases free spot selection to N/S/E/W and rejects invalid sides."""
        t = Tools(self.src)
        b = Board(self.src / "b.kicad_pcb")
        want = (10.0, 0.0)
        self.assertLess(_free_spots(b, "C2", want, 0, 3, set(), t.classes, t.scope, side="W")[0][0], want[0])
        self.assertGreater(_free_spots(b, "C2", want, 0, 3, set(), t.classes, t.scope, side="E")[0][0], want[0])
        self.assertLess(_free_spots(b, "C2", want, 0, 3, set(), t.classes, t.scope, side="N")[0][1], want[1])
        self.assertGreater(_free_spots(b, "C2", want, 0, 3, set(), t.classes, t.scope, side="S")[0][1], want[1])
        self.assertRaises(Rejected, t.call, "place_near", {"ref": "C2", "pad": "C1.1", "side": "NE"})
        self.assertRaises(Rejected, t.call, "place_group", {"moves": [{"ref": "C2", "pad": "C1.1", "side": "NE"}, {"ref": "R1", "pad": "J1.1"}]})

        def fake_run(self_, s, script, *args):
            txt = s.board.text
            i = 0
            while i < len(args):
                if args[i] == "set":
                    ref, nx, ny = args[i + 1], float(args[i + 2]), float(args[i + 3])
                    rot = int(args[i + 5])
                    txt = re.sub(
                        rf'\(at [^)]+\) (\(property "Reference" "{re.escape(ref)}"\))',
                        rf'(at {nx:g} {ny:g}{f" {rot}" if rot else ""}) \1',
                        txt,
                    )
                    i += 6
                else:
                    i += 1
            s.write(txt)

        with mock.patch.object(Tools, "_run", fake_run), \
                mock.patch.object(Tools, "_hits", lambda *_: {"unconnected_items": [], "violations": []}), \
                mock.patch.object(Tools, "_route", lambda *_: False):
            res_w = t.call("place_near", {"ref": "C2", "pad": "C1.1", "side": "W", "route": False})
            self.assertLess(res_w["now_at"][0], -2.0)
            (self.src / "b.kicad_pcb").write_text(BOARD.replace("(locked yes)", ""))
            t = Tools(self.src)
            res_g = t.call("place_group", {"moves": [{"ref": "C2", "pad": "C1.1", "side": "S"}, {"ref": "R1", "x": 30, "y": 2}], "route": False})
            self.assertGreater(res_g["now_at"]["C2"][1], 0.0)
            self.assertEqual(view.say({"type": "edit", "tool": "place_near", "args": {"ref": "C2", "pad": "C1.1", "side": "W"}, "result": {"ok": True, "changed": True}})["title"],
                             "Move C2 next to C1.1 (W)")
            self.assertEqual(view.say({"type": "edit", "tool": "place_group", "args": {"moves": [{"ref": "C2", "pad": "C1.1", "side": "S"}, {"ref": "R1", "x": 30, "y": 2}]}, "result": {"ok": True, "changed": True}})["title"],
                             "Move C2 next to C1.1 (S), R1 to (30, 2)")

    def test_order_of_many_parts_is_capped(self):
        """Every order of 14 parts costs the same until the last part, so the bound cuts nothing: the step limit must."""
        refs = [f"C{i}" for i in range(14)]
        b, calls = mock.Mock(poses={r: (0, 0, 0, "F.Cu") for r in refs}), []
        def spots(_, ref, want, *a, **k):
            calls.append(ref)
            return [(1 + .01 * (len(calls) % 7), 0)]
        with mock.patch.object(tools, "_free_spots", spots), mock.patch.object(tools, "ORDER_STEPS", 300):
            got = Tools(self.src)._order(b, [(r, 1, 0, 0, 3) for r in refs], set())
        self.assertEqual(sorted(m[0] for m in got), sorted(refs))
        self.assertLess(len(calls), 300 * 14 * 2)

    def test_group_move_swaps_two_parts(self):
        """C1 and C2 trade places in one batch: each may take the spot the other leaves."""
        def fake_run(_, s, script, *ops):
            txt = s.board.text
            for i in (i for i, o in enumerate(ops) if o == "set"):
                ref, nx = ops[i + 1], ops[i + 2]
                txt = re.sub(rf'\(at [^)]+\) (\(property "Reference" "{ref}"\))', rf"(at {nx:g} 0) \1", txt)
            s.write(txt)
        def no_seq(*_):
            raise AssertionError("the batch should place both parts")
        t = Tools(self.src)
        with mock.patch.object(Tools, "_run", fake_run), mock.patch.object(Tools, "_place_seq", no_seq), \
                mock.patch.object(Tools, "_hits", lambda *_: {"unconnected_items": [], "violations": []}):
            t._poses([("C1", 10, 0, 0, .5), ("C2", -10, 0, 0, .5)], route=False)
        self.assertEqual([t.board.poses[r][0] for r in ("C1", "C2")], [10, 0])

    def test_unconnected_pin_does_not_block_a_move(self):
        """R1's second pin is alone on net X(1): the move needs no permission for it and does not route it."""
        (self.src / "b.kicad_pcb").write_text(BOARD.replace("(locked yes)", ""))
        t, calls = Tools(self.src, Spec(Scope(["R1"], ["SIG2"]))), []
        with mock.patch.object(Tools, "_place_batch", lambda *_: True), mock.patch.object(Tools, "_place_seq", lambda _, s, base, *__: ({"unconnected_items": [], "violations": []}, base)), \
                mock.patch.object(Tools, "_route", lambda _, s, nets, *o: calls.append(nets)), mock.patch.object(Tools, "_kept", lambda *_: None):
            t._poses([("R1", 1, 0, 0, 1)], route=True)
        self.assertEqual(calls[0], ["SIG2"])

    def test_poses_uses_move_via_cost_and_falls_back(self):
        """_poses routes with MOVE_VIA_COST (--via-cost 200) and falls back to default routing if incomplete or lost."""
        def fake_run(self_, s, script, *args):
            ref, nx, ny = args[1], float(args[2]), float(args[3])
            txt = s.board.text
            x0, y0, *_ = s.board.poses[ref]
            s.write(txt.replace(f'(at {x0:g} {y0:g}) (property "Reference" "{ref}")', f'(at {nx:g} {ny:g}) (property "Reference" "{ref}")'))

        empty = {"unconnected_items": [], "violations": []}
        # 1. High via-cost succeeds -> no fallback call
        t, calls = Tools(self.src), []
        def route_ok(_, s, nets, *opts):
            calls.append((nets, opts))
            s.write(s.board.text[:-1] + track("SIG", -1, 0, 12, 0) + ")")
            return False
        with mock.patch.object(Tools, "_run", fake_run), mock.patch.object(Tools, "_hits", lambda *_: empty), mock.patch.object(Tools, "_route", route_ok):
            t.call("place_at", {"ref": "C2", "x": 13, "y": 0})
        self.assertEqual(calls, [(["SIG"], ("--via-cost", 200))])

        # 2. High via-cost leaves net incomplete/empty -> fallback succeeds and is kept
        (self.src / "b.kicad_pcb").write_text(BOARD)
        t, calls = Tools(self.src), []
        def route_fb(_, s, nets, *opts):
            calls.append((nets, opts))
            if opts:
                return True
            s.write(s.board.text[:-1] + track("SIG", -1, 0, 12, 0) + ")")
            return False
        with mock.patch.object(Tools, "_run", fake_run), mock.patch.object(Tools, "_hits", lambda *_: empty), mock.patch.object(Tools, "_route", route_fb):
            res = t.call("place_at", {"ref": "C2", "x": 13, "y": 0})
        self.assertEqual(calls, [(["SIG"], ("--via-cost", 200)), (["SIG"], ())])
        self.assertEqual(res["maybe_open"], [])
        self.assertGreater(t.board.length("SIG"), 0)

        # 3. High via-cost is incomplete (0 lost), fallback loses the net (1 lost) -> high via-cost board is restored
        (self.src / "b.kicad_pcb").write_text(BOARD)
        t, calls = Tools(self.src), []
        def route_keep_tried(_, s, nets, *opts):
            calls.append((nets, opts))
            if opts:
                s.write(s.board.text[:-1] + track("SIG", -1, 0, 12, 0) + ")")
                return True
            return True
        with mock.patch.object(Tools, "_run", fake_run), mock.patch.object(Tools, "_hits", lambda *_: empty), mock.patch.object(Tools, "_route", route_keep_tried):
            t.call("place_at", {"ref": "C2", "x": 13, "y": 0})
        self.assertEqual(calls, [(["SIG"], ("--via-cost", 200)), (["SIG"], ())])
        self.assertGreater(t.board.length("SIG"), 0)

    def test_tap_before_route_and_preserved_on_fallback(self):
        """_tap runs before _route so signal routing sees the tap, and MOVE_VIA_COST fallback preserves the tap."""
        def fake_run(self_, s, script, *args):
            ref, nx, ny = args[1], float(args[2]), float(args[3])
            txt = s.board.text
            x0, y0, *_ = s.board.poses[ref]
            s.write(txt.replace(f'(at {x0:g} {y0:g}) (property "Reference" "{ref}")', f'(at {nx:g} {ny:g}) (property "Reference" "{ref}")'))

        t, events, tap_seen_in_route = Tools(self.src), [], []
        open_gnd = {"unconnected_items": [{"items": [{"description": "Pad 2 [GND] of C1 on F.Cu"}]}], "violations": []}

        def fake_tap(self_, s, net, name, ref):
            events.append(("tap", net, name, ref))
            s.write(s.board.text[:-1] + track("GND", 0, 2, 0, 3) + ")")
            return True

        def fake_route(self_, s, nets, *opts):
            events.append(("route", opts))
            tap_seen_in_route.append(((0.0, 2.0), (0.0, 3.0)) in {c.points for c in s.board.copper if c.net == "GND"})
            if opts:
                return True   # force fallback to `placed`
            s.write(s.board.text[:-1] + track("SIG", 0, 0, 9, 0) + ")")
            return False

        with mock.patch.object(Tools, "_run", fake_run), mock.patch.object(Tools, "_hits", lambda *_: open_gnd), \
                mock.patch.object(Tools, "_tap", fake_tap), mock.patch.object(Tools, "_route", fake_route):
            t.call("place_at", {"ref": "C1", "x": 1, "y": 0})
        self.assertEqual(events, [("tap", "GND", "2", "C1"), ("route", ("--via-cost", 200)), ("route", ())])
        self.assertEqual(tap_seen_in_route, [True, True])
        self.assertIn(((0.0, 2.0), (0.0, 3.0)), {c.points for c in t.board.copper if c.net == "GND"})

    def test_corridor_parts_crossings_and_state_rendering(self):
        """corridor_parts, crossings, and state(obs) expose obstacles, crossings, and far parts without breaking minimal obs."""
        u1 = ('(footprint "x" (layer "F.Cu") (at 0 0) (property "Reference" "U1") '
              '(pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "F.Cu") (net "N1")) '
              '(pad "2" smd rect (at 4 0) (size 0.6 0.6) (layers "F.Cu") (net "N2")))')
        r1 = ('(footprint "x" (layer "F.Cu") (at 4 4) (property "Reference" "R1") '
              '(pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "F.Cu") (net "N1")) '
              '(pad "2" smd rect (at 0 1) (size 0.6 0.6) (layers "F.Cu") (net "GND")))')
        r2 = ('(footprint "x" (layer "F.Cu") (at 0 4) (property "Reference" "R2") '
              '(pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "F.Cu") (net "N2")) '
              '(pad "2" smd rect (at 0 1) (size 0.6 0.6) (layers "F.Cu") (net "GND")))')
        r3 = ('(footprint "x" (layer "F.Cu") (at 2 2) (property "Reference" "R3") '
              '(pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "F.Cu") (net "N3")) '
              '(pad "2" smd rect (at 0 1) (size 0.6 0.6) (layers "F.Cu") (net "GND")))')
        r4_back = ('(footprint "x" (layer "B.Cu") (at 0 5) (property "Reference" "R4") '
                   '(pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "B.Cu") (net "N4")) '
                   '(pad "2" smd rect (at 0 1) (size 0.6 0.6) (layers "B.Cu") (net "GND")))')
        u2_back = ('(footprint "x" (layer "B.Cu") (at 4 0) (property "Reference" "U2") '
                   '(pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "B.Cu") (net "N4")))')
        board = "(kicad_pcb " + "\n".join([
            '(layers (0 "F.Cu" signal) (2 "B.Cu" signal))',
            u1, u2_back, r1, r2, r3, r4_back, '(zone (net "GND") (layer "B.Cu"))',
        ]) + ")"
        (self.src / "b.kicad_pcb").write_text(board)
        t = Tools(self.src, Spec(Scope(allowed_refs=["R1", "R2", "R3", "R4"])))
        self.assertEqual(t.corridor_parts("N1"), ["R3"])
        self.assertEqual(t.corridor_parts("N2"), ["R3"])
        self.assertEqual(t.crossings(), [{"a": "R1", "net_a": "N1", "b": "R2", "net_b": "N2"}])

        minimal_obs = dict(
            score=(0, 0, 0, 10.0), best=(0, 0, 0, 10.0), edits_left=6, problems=[], constraint_violations=[],
            suspects=[dict(net="N1", open=False, length_mm=6.0, vias=1, ideal_mm=4.0, excess_mm=9.5, in_the_way=["track of N2"])],
            parts=[], focus=[],
        )
        self.assertIn("N1:", model.state(minimal_obs))
        rich_obs = {
            **minimal_obs,
            "suspects": [{**minimal_obs["suspects"][0], "blocking_parts": ["R3"]}],
            "crossings": [{"a": "R1", "net_a": "N1", "b": "R2", "net_b": "N2"}],
            "parts": t.describe_parts(),
        }
        rendered = model.state(rich_obs)
        self.assertIn("movable parts in way: R3", rendered)
        self.assertIn("Crossing connections (swap parts with place_group): R1 (N1) x R2 (N2)", rendered)
        self.assertIn("Far parts (>=2 mm from target):", rendered)
        self.assertIn("R1 (5.7 mm -> U1.1)", rendered)

    def test_near_bridging_and_radial_orientation(self):
        """2-signal bridging anchors at clamped midpoint; 0/1-signal radial orientation rotates per landing side."""
        # 1. 2-signal bridging (unclamped midpoint and >2.5 mm clamped anchor)
        u1 = ('(footprint "x" (layer "F.Cu") (at 0 0) (property "Reference" "U1") '
              '(pad "1" smd rect (at 0 0) (size 0.6 0.6) (layers "F.Cu") (net "S1")) '
              '(pad "2" smd rect (at 4 0) (size 0.6 0.6) (layers "F.Cu") (net "S2")))')
        l1 = part("L1", 10, "S1", "S2")
        (self.src / "b.kicad_pcb").write_text("(kicad_pcb " + "\n".join(['(layers (0 "F.Cu" signal) (2 "B.Cu" signal))', u1, l1]) + ")")
        t = Tools(self.src, Spec(Scope(allowed_refs=["L1"])))
        dx, dy, turn = t._near("L1", "U1.1", None)
        self.assertEqual((round(10 + dx, 3), round(dy, 3), turn % 360), (2.0, 0.0, 0))   # midpoint of (0,0) and (4,0)

        u1_far = u1.replace("(at 4 0)", "(at 10 0)")
        (self.src / "b.kicad_pcb").write_text("(kicad_pcb " + "\n".join(['(layers (0 "F.Cu" signal) (2 "B.Cu" signal))', u1_far, l1]) + ")")
        t = Tools(self.src, Spec(Scope(allowed_refs=["L1"])))
        dx, dy, turn = t._near("L1", "U1.1", None)
        self.assertEqual((round(10 + dx, 3), round(dy, 3), turn % 360), (2.5, 0.0, 0))   # midpoint (5,0) clamped to 2.5 mm from (0,0)

        # 2. Radial orientation map and _free_spots / _poses integration
        u5 = ('(footprint "x" (layer "F.Cu") (at 0 0) (property "Reference" "U5") '
              '(pad "1" smd rect (at 0 -1) (size 0.6 0.6) (layers "F.Cu") (net "SIG")) '
              '(pad "2" smd rect (at 0 1) (size 0.6 0.6) (layers "F.Cu") (net "OTHER")))')
        r14 = part("R14", 10, "SIG", "GND")   # pad 1 (SIG) at dx=-1, pad 2 (GND) at dx=+1
        (self.src / "b.kicad_pcb").write_text("(kicad_pcb " + "\n".join([
            '(layers (0 "F.Cu" signal) (2 "B.Cu" signal))', u5, r14, '(zone (net "GND") (layer "B.Cu"))',
        ]) + ")")
        t = Tools(self.src, Spec(Scope(allowed_refs=["R14"])))
        radial = t._radial("R14", "U5.1", None)
        self.assertIsNotNone(radial)
        self.assertEqual(radial[1], {"E": 0, "W": 180, "S": 270, "N": 90})
        self.assertEqual(_spot_turn((0, -3), 0, radial), 90)
        self.assertEqual(_spot_turn((0, 1), 0, radial), 270)
        spots = _free_spots(t.board, "R14", (0, -2), 0, 5, {"SIG", "GND"}, t.classes, t.scope, side="N", radial=radial)
        self.assertTrue(spots and spots[0][1] < -1.0)

        rots = []
        def fake_run(self_, s, script, *args):
            ref, nx, ny = args[1], float(args[2]), float(args[3])
            rot = int(args[args.index("--rot") + 1])
            rots.append(rot)
            x0, y0, *_ = s.board.poses[ref]
            s.write(s.board.text.replace(f'(at {x0:g} {y0:g}) (property "Reference" "{ref}")', f'(at {nx:g} {ny:g} {rot}) (property "Reference" "{ref}")'))
        with mock.patch.object(Tools, "_run", fake_run), \
                mock.patch.object(Tools, "_hits", lambda *_: {"unconnected_items": [], "violations": []}), \
                mock.patch.object(Tools, "_route", lambda *_: False):
            res = t.call("place_near", {"ref": "R14", "pad": "U5.1", "side": "N", "route": False})
        self.assertEqual(rots, [90])
        self.assertLess(res["now_at"][1], -1.0)

    def test_krt_defer_audits_and_place_group_batching(self):
        """--defer-audits is added only for route.py; place_group batches place_pose.py into one call."""
        import subprocess
        from pcb_agent import krt as krt_mod

        seen_cmds = []
        def fake_popen(cmd, **kw):
            seen_cmds.append(cmd)
            m = mock.MagicMock()
            m.communicate.return_value = ("", "")
            m.returncode = 0
            return m

        with mock.patch.object(subprocess, "Popen", fake_popen):
            krt_mod.krt("py_router/route.py", "in.kicad_pcb", "out.kicad_pcb", "--nets", "A")
            krt_mod.krt("py_router/route_diff.py", "in.kicad_pcb", "out.kicad_pcb", "--nets", "A", "B")
        self.assertIn("--defer-audits", seen_cmds[0])
        self.assertNotIn("--defer-audits", seen_cmds[1])

        (self.src / "b.kicad_pcb").write_text(BOARD.replace("(locked yes)", ""))
        t, pose_calls = Tools(self.src), []

        def fake_run(self_, s, script, *args):
            pose_calls.append(args)
            txt, i = s.board.text, 0
            while i < len(args):
                if args[i] == "set":
                    ref, nx, ny, rot = args[i + 1], float(args[i + 2]), float(args[i + 3]), int(args[i + 5])
                    txt = re.sub(
                        rf'\(at [^)]+\) (\(property "Reference" "{re.escape(ref)}"\))',
                        rf'(at {nx:g} {ny:g}{f" {rot}" if rot else ""}) \1',
                        txt,
                    )
                    i += 6
                else:
                    i += 1
            s.write(txt)

        with mock.patch.object(Tools, "_run", fake_run), \
                mock.patch.object(Tools, "_hits", lambda *_: {"unconnected_items": [], "violations": []}):
            t.call("place_group", {"moves": [{"ref": "C2", "pad": "C1.1", "side": "S"}, {"ref": "R1", "x": 30, "y": 2}], "route": False})
        self.assertEqual(len(pose_calls), 1)
        self.assertEqual(pose_calls[0].count("set"), 2)

    def test_route_merges_rail_and_targeted_via_cost_fallback(self):
        """_route merges same-(width, neck) signal+rail nets with --ordering original; targeted fallback retries only incomplete nets."""
        rail_board = "(kicad_pcb " + "\n".join([
            '(layers\n  (0 "F.Cu" signal)\n  (2 "B.Cu" signal))',
            part("U1", 0, "S1", "VCC"),
            part("R1", 5, "S1", "VCC"),
            part("R2", 10, "S2", "VCC"),
            *[part(f"U{i}", 20 + 5 * i, "VCC", f"X{i}") for i in range(2, 6)],
            track("S1", -1, 0, 4, 0),
            track("S2", 9, 0, 15, 0),
            track("VCC", 1, 0, 6, 0),
        ]) + ")"
        (self.src / "b.kicad_pcb").write_text(rail_board)
        t = Tools(self.src)

        routed_calls = []
        def fake_run(self_, s, script, *args):
            routed_calls.append(args)
            if "--json-out" in args:
                rep = Path(args[args.index("--json-out") + 1])
                rep.write_text(json.dumps({"pad_pairs_connected": 2, "pad_pairs_total": 3, "failed_multipoint": [{"net_name": "VCC"}]}))

        with mock.patch.object(Tools, "_run", fake_run), t._scratch() as s:
            inc = t._route(s, ["VCC", "S1", "S2"], "--via-cost", 200)
        self.assertTrue(inc)
        self.assertEqual(len(routed_calls), 1)   # single merged route.py call!
        nets_idx = routed_calls[0].index("--nets")
        end_idx = routed_calls[0].index("--via-cost")
        self.assertEqual(routed_calls[0][nets_idx + 1:end_idx][-1], "VCC")   # rail ordered last
        self.assertIn("--ordering", routed_calls[0])
        self.assertEqual(t._last_incomplete, {"VCC"})

        # Targeted fallback on R1 move (signal = {S1, VCC}): vc=200 leaves only VCC incomplete -> fallback retries ONLY [VCC]!
        t = Tools(self.src)
        fallback_calls = []
        def fake_run_pos(self_, s, script, *args):
            if script.endswith("place_pose.py"):
                ref, nx, ny = args[1], float(args[2]), float(args[3])
                x0, y0, *_ = s.board.poses[ref]
                s.write(s.board.text.replace(f'(at {x0:g} {y0:g}) (property "Reference" "{ref}")', f'(at {nx:g} {ny:g}) (property "Reference" "{ref}")'))
                return
            nets_start = args.index("--nets") + 1
            nets_end = next(j for j in range(nets_start, len(args)) if str(args[j]).startswith("--"))
            nets = list(args[nets_start:nets_end])
            fallback_calls.append((nets, "--via-cost" in args))
            rep = Path(args[args.index("--json-out") + 1])
            if "--via-cost" in args:
                s.write(s.board.text[:-1] + track("S1", 0, 0, 4, 0) + track("VCC", 1, 0, 2, 0) + ")")
                rep.write_text(json.dumps({"pad_pairs_connected": 2, "pad_pairs_total": 3, "failed_multipoint": [{"net_name": "VCC"}]}))
            else:
                s.write(s.board.text[:-1] + track("VCC", 1, 0, 6, 0) + ")")
                rep.write_text(json.dumps({"pad_pairs_connected": 3, "pad_pairs_total": 3}))

        with mock.patch.object(Tools, "_run", fake_run_pos), \
                mock.patch.object(Tools, "_hits", lambda *_: {"unconnected_items": [], "violations": []}):
            res = t.call("place_at", {"ref": "R1", "x": 6, "y": 1})
        self.assertEqual(res["maybe_open"], [])
        self.assertEqual(fallback_calls, [(["S1", "VCC"], True), (["VCC"], False)])

    def test_delta_parts_and_in_process_render(self):
        """state(obs, prev_parts) emits compact deltas on unchanged/changed parts, and render_to_png renders 640px in-process."""
        from PIL import Image
        from pcb_agent import render

        p1 = dict(ref="R1", at=[1.0, 2.0], angle=0.0, connects=[dict(net="S1", pins=2, pin="1", pad=[0.0, 2.0], nearest="U1.1", at=[0.0, 0.0], mm=2.0)])
        p2 = dict(ref="R2", at=[5.0, 6.0], angle=90.0, connects=[dict(net="S2", pins=2, pin="1", pad=[5.0, 5.0], nearest="U1.2", at=[5.0, 0.0], mm=5.0)])
        obs = dict(score=(0, 0, 0, 10.0), best=(0, 0, 0, 10.0), edits_left=6, problems=[], constraint_violations=[],
                   suspects=[], parts=[p1, p2], focus=[])
        full = model.state(obs)
        self.assertIn("Parts you may move", full)
        unchanged = model.state(obs, prev_parts={"R1": p1, "R2": p2})
        self.assertIn("Parts unchanged.", unchanged)
        self.assertNotIn("R2 (5.0,6.0)", unchanged)
        p1_moved = {**p1, "at": [1.5, 2.0]}
        delta = model.state({**obs, "parts": [p1_moved, p2]}, prev_parts={"R1": p1, "R2": p2})
        self.assertIn("Parts moved/changed:", delta)
        self.assertIn("R1 (1.5,2.0)", delta)
        self.assertNotIn("R2 (5.0,6.0)", delta)

        out = self.dir / "inproc.png"
        legend = render.render_to_png(str(self.src / "b.kicad_pcb"), str(out), {"target": "SIG", "blockers": ["GND"], "parts": ["C2"]})
        self.assertIn("White edge = SIG", legend)
        with Image.open(out) as im:
            self.assertEqual(im.size, (640, 640))

    def test_finish_moves_retries_with_blocking_rail_last(self):
        """If finish_moves fails to reconnect a signal net after a shared rail from the same move was routed, it retries with the rail last."""
        rail_board = "(kicad_pcb " + "\n".join([
            '(layers\n  (0 "F.Cu" signal)\n  (2 "B.Cu" signal))',
            part("U1", 0, "S1", "VCC"),
            part("R1", 5, "S1", "VCC"),
            *[part(f"U{i}", 20 + 5 * i, "VCC", f"X{i}") for i in range(2, 6)],
            track("VCC", 1, 0, 6, 0),
        ]) + ")"
        (self.src / "b.kicad_pcb").write_text(rail_board)
        empty, calls = {"violations": [], "unconnected_items": []}, []

        class MoveAndRail:
            name = "move_and_rail"

            def act(self, obs):
                if not obs["results"]:
                    return "place_group", {"moves": [], "route": False}
                return "submit", {}

        def edit(tools, name, args):
            calls.append((name, args.get("nets")))
            if name == "place_group":
                return {"changed": True, "maybe_open": ["VCC", "S1"]}
            if args["nets"] == ["S1"]:
                return {"changed": False}   # blocked by VCC
            tools.pcb.write_text(tools.board.text[:-1] + track("S1", -1, 0, 4, 0) + ")")
            tools.reload()
            return {"changed": True, "nets": {"S1": {"length_mm": [0, 5]}, "VCC": {"length_mm": [5, 5]}}}

        with mock.patch.object(loop, "drc", lambda *a, **k: empty), mock.patch.object(Tools, "_drc", lambda *_: empty), mock.patch.object(Tools, "call", edit):
            loop.Harness(self.src, self.dir / "run", loop.Limits(max_edits=2, transactions=1)).run(MoveAndRail())
        self.assertEqual(calls, [("place_group", None), ("reroute_nets", ["S1"]), ("reroute_nets", ["S1", "VCC"])])
        log = [json.loads(l) for l in (self.dir / "run" / "log.jsonl").read_text().splitlines()]
        tx = next(r for r in log if r["type"] == "transaction")
        self.assertNotEqual(tx["verdict"], "finish_failed")

    def test_poses_falls_back_when_move_via_cost_rejects(self):
        """If routing at MOVE_VIA_COST raises Rejected (e.g. uncoupled diff pair), _poses restores placed board and falls back to default routing."""
        def fake_run(self_, s, script, *args):
            ref, nx, ny = args[1], float(args[2]), float(args[3])
            x0, y0, *_ = s.board.poses[ref]
            s.write(s.board.text.replace(f'(at {x0:g} {y0:g}) (property "Reference" "{ref}")', f'(at {nx:g} {ny:g}) (property "Reference" "{ref}")'))

        t, calls = Tools(self.src), []
        def route_reject_high_via(_, s, nets, *opts):
            calls.append((nets, opts))
            if opts:
                s.write(s.board.text[:-1] + track("SIG", 0, 0, 1, 0) + ")")
                raise Rejected("could not route as a coupled pair")
            s.write(s.board.text[:-1] + track("SIG", -1, 0, 12, 0) + ")")
            return False

        with mock.patch.object(Tools, "_run", fake_run), \
                mock.patch.object(Tools, "_hits", lambda *_: {"unconnected_items": [], "violations": []}), \
                mock.patch.object(Tools, "_route", route_reject_high_via):
            res = t.call("place_at", {"ref": "C2", "x": 13, "y": 0})
        self.assertEqual(calls, [(["SIG"], ("--via-cost", 200)), (["SIG"], ())])
        self.assertEqual(res["maybe_open"], [])
        self.assertEqual(round(t.board.length("SIG"), 1), 13.0)
    def test_search_swap_and_exact_layout(self):
        """B3: a swap kick trades two parts' places on the lifted board; place_layout passes exact spots (radius 0) and leaves out parts already there."""
        t = Tools(self.src, Spec(Scope(["C1", "C2"], ["SIG"])))
        s = search.Search(t, ["C1", "C2"])
        lay = s.apply({}, {"op": "swap", "ref": "C1", "other": "C2"})
        self.assertEqual(lay, {"C1": (10, 0, 0), "C2": (-10, 0, 0)})
        self.assertTrue(s.legal(lay, ["C1", "C2"]))
        with self.assertRaises(ValueError):
            s.apply({}, {"op": "turn_cluster", "ref": "C1", "angle": 90})   # not an IC
        moves = s.moves(lay)
        self.assertTrue(search.same(moves, s.moves(lay)) and not search.same(moves, s.moves({})))
        with mock.patch.object(Tools, "_poses", lambda _, plan, route, keep_all=True, lift=(): (plan, keep_all, lift)):   # a layout may leave a net open: the score judges it
            self.assertEqual(t.call("place_layout", {"moves": [*moves[:1], dict(moves[1], x=10, y=0, angle=0)]}),
                             ([("C1", 10, 0, 0, 0)], False, ["C1", "C2"]))   # B3.5: C2 stays put, but its tracks are lifted as the search lifted them
    def test_order_survives_a_part_without_a_spot(self):
        """B3 arm 1 crashed in _order: a part with no free spot and a radial turn table (place_near) asked _spot_turn about spot None."""
        t = Tools(self.src)
        radial = ((0, 0), {"N": 0, "S": 0, "E": 0, "W": 0})
        with mock.patch.object(tools, "_free_spots", lambda *a, **k: []):
            self.assertEqual(len(t._order(t.board, [("C1", 1, 0, 0, 1, None, radial), ("C2", 1, 0, 0, 1, None, radial)], set())), 2)

    def test_layout_fixes_open_signal_nets_then_judges(self):
        """B3.5: a routed layout with no added errors and 1-4 open gets quick reroutes of its open signal nets (not the pour's), then is judged."""
        ns = types.SimpleNamespace
        p = search.Layout()
        p.began, p.start, p.tools, p.judge = 0, ns(pour={"GND"}), ns(scope=ns(allowed_nets=["SIG", "GND"])), True
        obs = dict(results=[], score=[0, 2, 0, 0, 9], best=[0, 3, 0, 0, 5],
                   suspects=[dict(net="GND", open=True, blocking_nets=[]), dict(net="SIG", open=True, blocking_nets=["X"])])
        self.assertEqual([p.act(obs) for _ in range(3)], [("reroute_net", {"net": "SIG"}), ("reroute_nets", {"nets": ["SIG", "X"]}), ("revert", {"reason": "back to the best board"})])
        p.judge = True
        self.assertEqual(p.act(dict(obs, results=[dict(ok=False)]))[0], "submit")
        self.assertEqual(p.act(obs)[0], "revert")   # a refused layout gets no reroutes
        p.judge = True
        self.assertEqual(p.act(obs)[0], "reroute_net")
        self.assertEqual(p.act(dict(obs, score=[1, 2, 0, 0, 9]))[0], "revert")   # a fix that broke DRC stops the fixing

    def test_settle_keeps_the_full_clearance(self):
        """C1's refusals: a kicked part settled at the edit tools' 80% clearance, and KiCad's DRC then refused the whole layout."""
        (self.src / "b.kicad_pro").write_text('{"net_settings": {"classes": [{"name": "Default", "clearance": 0.5}]}}')
        t = Tools(self.src, Spec(Scope(["C1", "C2"], ["SIG"])))
        s, lay = search.Search(t, ["C1", "C2"]), {"C2": (-10, 1.05, 0)}   # C2's pads 0.45 mm from C1's: 90% of the clearance
        self.assertTrue(_free_spots(s.near, "C2", (0, 1.05), 0, 0, ["SIG"], t.classes, t.scope, placed=[("C1", (0, 0), 0)]))
        self.assertFalse(s.legal(lay, ["C2"], roomy=False))
        at = s.settle(lay, ["C2"])["C2"]
        self.assertGreaterEqual(math.hypot(max(0, abs(at[0] + 10) - .6), max(0, abs(at[1]) - .6)), .5)

    def test_layout_rounds_sweep_then_kick_the_best_board(self):
        """C1: every round searches the board as it is now, not the start board. Sweeps until a layout beats the start, then kicks, then a sweep after RESTART stalled rounds."""
        built, did = [], []

        class Fake:
            refs, w = [], {}
            def __init__(self, tools, refs, w):
                built.append(tools.now)
            def evict(self, lay):
                return lay
            def sweep(self, lay, rng, deadline):
                did.append("sweep")
                return lay
            def anneal(self, lay, *a):
                return lay, 0, 1
            def moves(self, lay):
                return [dict(ref="C1", x=len(did), y=0, angle=0)]
            def terms(self, lay):
                return {}
        p = search.Layout()
        p.kick = types.SimpleNamespace(propose=lambda s, obs, lay: (did.append("kick") or [], lay))
        p.began, p.start, p.tools = time.monotonic(), Fake(types.SimpleNamespace(now=None), [], {}), types.SimpleNamespace(now=0)
        with mock.patch.object(search, "Search", Fake):
            for i, best in enumerate([9, 9, 5, 5, 5, 5, 5, 4]):
                p.tools.now = i
                self.assertTrue(p._next(dict(best=[0, best])))
        self.assertEqual(did, ["sweep"] * 2 + ["kick"] * 3 + ["sweep"] + ["kick"] * 2)
        self.assertEqual(built, [None, *range(8)])

    def test_sweep_keeps_the_cheapest_ic_turn(self):
        """C1: each IC is tried at its other three angles in memory, and the cheapest layout after a short anneal is kept; a turn that cannot be done is skipped."""
        def apply(lay, op):
            if op["angle"] == 270:
                raise ValueError("no room")
            return {**lay, op["ref"]: lay.get(op["ref"], 0) + op["angle"]}
        s = types.SimpleNamespace(ics=["U1", "U2"], apply=apply, anneal=lambda lay, rng, steps, t0=None, deadline=None: (lay, abs(lay.get("U1", 0) - 180) + lay.get("U2", 0), steps))
        self.assertEqual(search.Search.sweep(s, {}, None), {"U1": 180})

    def test_split_pour_reroutes_the_nearest_nets_off_its_layer(self):
        """C2: a cut-off pour piece gets the nearest nets on its layer rerouted with that layer avoided, nearest first; other layers and far nets are left."""
        cu = lambda net, layer, *pts: types.SimpleNamespace(net=net, layer=layer, points=pts)
        b = types.SimpleNamespace(copper=[cu("FAR", "B.Cu", (40, 40)), cu("NEAR", "B.Cu", (22, 9)), cu("NEXT", "B.Cu", (23, 11)), cu("TOP", "F.Cu", (20, 9)), cu("GND", "B.Cu", (20, 9))])
        obs = dict(pcb="x", nets=["FAR", "NEAR", "NEXT", "TOP"], suspects=[], results=[], best=[0, 1, 0, 0, 9],
                   problems=["open: the GND pour is split: the piece on B.Cu at x 19.0 to 20.4, y 8.5 to 9.3 is cut off from the rest"])
        with mock.patch.object(policies, "Board", lambda _: b):
            p = policies.Scripted()
            self.assertEqual([p.act(obs) for _ in range(2)], [("reroute_net", {"net": n, "avoid_layer": "B.Cu"}) for n in ("NEAR", "NEXT")])

    def test_a_block_pin_cut_off_from_its_pour_is_rejoined(self):
        """C5: acoustic-power's U4 output stayed open, because +1V8 has a pour and is no net of the scope. Polish now asks for it, and the tool allows it for a movable part."""
        obs = dict(pcb="x", nets=["SIG"], pours=["+1V8", "GND"], suspects=[], results=[], best=[0, 2, 0, 0, 9],
                   problems=["open: +1V8: track on F.Cu at (1.0, 2.0) <-> U4.5 at (3.0, 4.0), 2.8 mm apart", "open: the GND pour is split: the pour on F.Cu is in pieces"])
        p = policies.Scripted()
        self.assertEqual([p.act(obs)[1:] for _ in range(1)], [({"net": "+1V8"},)])
        self.assertEqual(p.act(dict(obs, best=[0, 2, 0, 0, 8]))[0], "escalate")   # a shorter board is no reason to try the same rejoin again
        plane = lambda net, layer: f'(zone (net "{net}") (layer "{layer}") (polygon (pts (xy -9 -9) (xy 9 -9) (xy 9 9))))'
        text = BOARD.replace('(layers (0 "F.Cu" signal) (2 "B.Cu" signal))', '(layers\n (0 "F.Cu" signal)\n (4 "In1.Cu" signal)\n (6 "In2.Cu" signal)\n (2 "B.Cu" signal))')
        (self.src / "b.kicad_pcb").write_text(text[:-1] + plane("+1V8", "In1.Cu") + plane("+1V8", "In2.Cu") + plane("GND", "In2.Cu") + plane("+1V8", "B.Cu") + ")")
        t = Tools(self.src, Spec(Scope(["C1"], ["SIG"], [-3, -3, 13, 3])))
        wide = lambda *p: track("GND", *p).replace("width 0.2", "width 0.8")
        joins, detour, tail, far = track("GND", 1, 0, 1, -1), wide(5, 2, 7, 2), wide(7, 2, 7, 1), wide(40, 0, 41, 0)   # far: KRT also tidies the net outside the box
        had, asked = t.board.counts(), []

        def route(s, nets, *options, **k):
            asked.extend(options)
            s.write(s.board.text[:-1] + "\n" + "\n".join([joins, detour, tail, far]) + ")")
        drc = lambda at: dict(violations=[], unconnected_items=[dict(items=[dict(description="Zone [GND] on B.Cu")])] * (2 - any(c.points == ((1, 0), (1, -1)) for c in at.board.copper)))
        with mock.patch.object(t, "_route", route), mock.patch.object(t, "_drc", drc), mock.patch.dict(t.widths, GND=(.3, .3, .2)):
            t.call("reroute_net", {"net": "GND"})
        self.assertEqual([(c[2], c[5]) for c in t.board.counts() - had], [(((1, -1), (1, 0)), .3)])   # only what joins the pad, and as wide as most of the net
        self.assertEqual(asked, ["--layers", "F.Cu", "In1.Cu", "In2.Cu", "B.Cu", "--layer-costs", 1, -1, 1, 1])   # not through the plane that is only +1V8's
        tapped = []   # a pad that a tap joins never goes to KRT
        opened = lambda at: dict(violations=[], unconnected_items=[] if tapped else [dict(items=[dict(description="Pad 2 [GND] of C1 on F.Cu")])])
        with mock.patch.object(t, "_drc", opened), mock.patch.object(t, "_tap", lambda s, *p: tapped.append(p) or True), mock.patch.object(t, "_rejoin", self.fail):
            t.call("reroute_net", {"net": "GND"})
        self.assertEqual(tapped, [("GND", "2", "C1")])
        with self.assertRaisesRegex(Rejected, "outside allowed_nets"):   # no part of the block is on the net
            Tools(self.src, Spec(Scope([], ["SIG"]))).call("reroute_net", {"net": "GND"})

    def test_decouple_names_the_pin_a_part_serves(self):
        """C5: C210 stood 15 mm from its regulator, beside a microphone on the same supply, and the score saw nothing wrong."""
        cap = part("C9", 4, "+1V8", "GND")
        ic = lambda ref, x: part(ref, x, "+1V8", "GND").replace("(pad", '(pad "3" smd rect (at 0 1) (size .6 .6) (layers "F.Cu") (net "+1V8")) (pad', 1)
        more = "".join(part(f"C{k}", 100 + 5 * k, "+1V8", "GND") for k in range(20, 24)) + part("R9", 200, "X", "GND") + part("R8", 210, "GND", "GND")
        (self.src / "b.kicad_pcb").write_text('(kicad_pcb (layers (0 "F.Cu" signal)) ' + ic("U1", 0) + cap + ic("U4", 40) + more + ")")
        b = Board(self.src / "b.kicad_pcb")
        stray = lambda owners=None: evaluate.clean.terms(b, ["C9"], owners)["stray_mm"]
        self.assertAlmostEqual(stray(), 3.162, 3)                       # U1.3, the nearest
        self.assertAlmostEqual(stray({"C9": "U4"}), 36, 3)              # U4.1 at x 39, from C9.1 at x 3
        self.assertAlmostEqual(stray({"C9": "U4.3"}), 37.014, 3)
        classes = types.SimpleNamespace(board_min=.1)
        Spec(Scope(["C9"], []), decouple={"C9": "U4.3"}).check(b, classes)
        for bad in ({"C9": "U7"}, {"C9": "U4.2"}, {"C9": "R9"}, {"C20": "U4"}):   # not there; only ground shared, twice; may not move
            self.assertRaisesRegex(ValueError, "decouple", Spec(Scope(["C9"], []), decouple=bad).check, b, classes)
        with mock.patch.object(Tools, "_scratch", Tools._scratch):
            s = search.Search(Tools(self.src, Spec(Scope(["U1", "U4", "C9"], []), decouple={"C9": "U4.3"})), ["U1", "U4", "C9"])
        self.assertEqual(s.cluster, {"U1": [], "U4": ["C9"]})           # it turns and shifts with U4, though U1 is nearer

    def test_place_bbox_fences_parts_and_allowed_bbox_tracks(self):
        """C5: +1V2 needed 3.5 mm more room round the FPGA than the parts did."""
        wide, tight = [-10, -10, 20, 10], [-3, -3, 13, 3]
        s = Scope(["C1"], ["SIG"], wide, tight)
        self.assertEqual([(s.inside(p), s.holds(p)) for p in ((0, 0), (0, 5), (0, 50))], [(True, True), (True, False), (False, False)])
        self.assertEqual([Scope(allowed_bbox=tight).holds(p) for p in ((0, 0), (0, 5))], [True, False])
        t = Tools(self.src, Spec(s))
        self.assertEqual(search.Search(t, ["C1"]).box, [-2, -2, 12, 2])
        with self.assertRaisesRegex(ValueError, "place_bbox"):
            Scope(allowed_bbox=tight, place_bbox=wide).check(t.board)

    def test_keepout_moves_parts_out_and_lets_tracks_through(self):
        """Phase 1: a part that starts in a keepout must leave it first, or place_layout refuses every layout."""
        scope = Scope(["C1"], ["SIG"], [-10, -10, 20, 10], keepout=[[-3, -2, 3, 2]])
        s = search.Search(Tools(self.src, Spec(scope)), ["C1"])
        self.assertFalse(s.legal({}, ["C1"]))
        lay = s.evict({})
        self.assertTrue(s.legal(lay, ["C1"], roomy=False))
        self.assertEqual(s.evict(lay), lay)
        scope.keepout = [[-3, 0, 3, .2]]   # no pad centre need be inside: the pads, or the courtyard if there is one, may not overlap
        s = search.Search(Tools(self.src, Spec(scope)), ["C1"])
        self.assertEqual([s.legal({"C1": (0, dy, 0)}, ["C1"], roomy=False) for dy in (-.2, -.4)], [False, True])
        self.assertEqual([clear_of([[2, -1, 3, 1]], [], Pad("C1", "", "", 0, 0, w, 1, 0, ["F.Cu"])) for w in (3.9, 4.1)], [True, False])
        scope.keepout = [[-50, -50, 50, 50]]
        with self.assertRaisesRegex(ValueError, "outside the keepout"):
            search.Search(Tools(self.src, Spec(scope)), ["C1"]).evict({})
        with self.assertRaisesRegex(ValueError, "keepout"):
            Scope(keepout=[[3, 0, 1, 1]]).check(Board(self.src / "b.kicad_pcb"))

    def test_gemma_kick_refuses_a_repeat(self):
        """B3.5: a kick already tried is sent back with its outcome, and the model asked again."""
        same, other = [dict(op="turn_cluster", ref="U1", angle=180)], [dict(op="swap", ref="C1", other="C2")]
        replies, answers = iter([("regroup", dict(why="", ops=same)), ("regroup", dict(why="", ops=other))]), []
        m = types.SimpleNamespace(stats=collections.Counter(), images=False, call_id=1, note=None, messages=[],
                                  _answer=answers.append)
        m._ask = lambda tools, r=replies: (m.messages.append({"role": "assistant"}), next(r))[1]
        k = model.GemmaKick(m)
        k.tried = [(same, "routed to [0, 4, 0, 0, 300]; did not beat [0, 3, 0, 0, 350]")]
        s = types.SimpleNamespace(ics=[], small=[], cluster={}, b=types.SimpleNamespace(poses={}), cost=lambda lay: 0, terms=lambda lay: {}, apply=lambda lay, op: lay)
        self.assertEqual(k.propose(s, dict(best=[0, 3], crossings=[], suspects=[], problems=["open: SIG"]), {})[0], other)
        self.assertIn("already tried", answers[0]["reason"])
        self.assertIn("open: SIG", m.messages[1]["content"])

if __name__ == "__main__":
    unittest.main()
