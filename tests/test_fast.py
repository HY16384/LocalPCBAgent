"""Checks that need neither KiCad nor the router.  python -m unittest discover tests"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pcb_agent import evaluate, loop
from pcb_agent.board import Board, ideal_length
from pcb_agent.krt import pattern
from pcb_agent.project import Snapshots, copy_project, fingerprint
from pcb_agent.spec import Classes, DiffPair, NetWidth, Scope, Spec
from pcb_agent.tools import Rejected, Tools, too_narrow


def part(ref, x, net1, net2):
    pads = "".join(f'(pad "{i}" smd rect (at {dx} 0) (size 0.6 0.6) (layers "F.Cu") (net "{n}"))' for i, dx, n in ((1, -1, net1), (2, 1, net2)))
    return f'(footprint "x" (layer "F.Cu") (at {x} 0) (property "Reference" "{ref}") {pads})'


def track(net, *p, locked=""):
    return f'(segment (start {p[0]} {p[1]}) (end {p[2]} {p[3]}) (width 0.2) (layer "F.Cu") (net "{net}") {locked})'


BOARD = "(kicad_pcb " + "\n".join([
    part("C1", 0, "SIG", "GND"), part("C2", 10, "SIG", "GND"), part("J1", 20, "SIG2", "GND"), part("R1", 30, "SIG2", "X(1)"),
    track("SIG", -1, 0, 9, 0), track("SIG2", 19, 0, 29, 0, locked="(locked yes)"),
    track("GND", 1, 0, 1, 2), '(via (at 1 2) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "GND"))',   # serves C1 only
    track("GND", 11, 0, 15, 0), track("GND", 15, 0, 21, 0),                                                   # shared by C2 and J1
    '(zone (net "GND") (layer "B.Cu"))', '(zone (net "SIG") (layer "F.Cu") (attr (teardrop (type padvia))))']) + ")"


class Fast(unittest.TestCase):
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
        Spec(declared=True, no_width_rule=["VBAT"]).check(b, classes)
        f = self.dir / "spec.json"
        f.write_text('{"version": 1, "hard_constraints": {"separation": []}}')
        self.assertRaisesRegex(ValueError, "separation", Spec.load, f)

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
                return "edit", {}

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


if __name__ == "__main__":
    unittest.main()
