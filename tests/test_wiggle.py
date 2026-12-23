"""The leash, the capacitor rule and the shifts of pcb_agent/wiggle.py, on boards small enough to work out by hand."""
import random
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pcb_agent.board import Board
from pcb_agent.spec import Scope, Spec
from pcb_agent.tools import Tools
from pcb_agent.wiggle import Leashed, troubled


def part(ref, x, y, *pads):
    return f'(footprint "x" (layer "F.Cu") (at {x} {y}) (property "Reference" "{ref}") ' + "".join(
        f'(pad "{i}" smd rect (at {dx} {dy}) (size 0.6 0.6) (layers "F.Cu") (net "{n}"))' for i, (dx, dy, n) in enumerate(pads, 1)) + ")"


# U1 with its capacitor C1 (1 mm from the pin) and a resistor R1; J1, far below, is what they connect to.
BOARD = "(kicad_pcb " + "\n".join([
    '(layers (0 "F.Cu" signal) (2 "B.Cu" signal))',
    part("U1", 0, 0, (-2, 0, "VCC"), (2, 0, "SIG"), (0, 2, "GND")), part("C1", -4, 0, (1, 0, "VCC"), (-1, 0, "GND")), part("R1", 5, 0, (-1, 0, "SIG"), (1, 0, "OUT")),
    part("J1", 5, 14, (0, 0, "OUT")), part("J2", -30, 9, (0, 0, "VCC"), (0, 2, "GND")), part("J3", 30, 9, (0, 0, "GND"), (0, 2, "GND"))]) + ")"
REFS = ["U1", "C1", "R1"]


class WiggleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.src = Path(self.tmp.name)

    def search(self, board=BOARD, **k):
        (self.src / "b.kicad_pcb").write_text(board)
        return Leashed(Tools(self.src, Spec(Scope(REFS, ["SIG", "OUT", "VCC", "GND"]), decouple={"C1": "U1.1"})), REFS, **k)

    def test_no_part_leaves_its_leash_or_turns(self):
        home = {"U1": (0, 0), "C1": (-4, 0), "R1": (5, 0)}
        for turning in ((), ("R1",)):
            s, rng, lay, turned = self.search(home=home, leash=1.5, turning=turning), random.Random(0), {}, set()
            for _ in range(3000):
                new, refs = s._step(lay, rng)
                if s.legal(new, refs):
                    lay = new
                    turned |= {r for r, at in lay.items() if at[2]}
                    self.assertLessEqual(max(abs(v) for at in lay.values() for v in at[:2]), 1.5)
                    self.assertLessEqual(s.stray(lay, "C1"), 3)
            self.assertEqual(turned, set(turning))
            self.assertGreater(len(lay), 1)

    def test_a_capacitor_stays_at_its_pin(self):
        """3 mm, or as far as it was drawn; it also counts when the chip is what moves away."""
        s = self.search()
        self.assertAlmostEqual(s.stray({}, "C1"), 1)
        self.assertTrue(s.legal({"C1": (-2, 0, 0)}, ["C1"]))
        self.assertFalse(s.legal({"C1": (-2.25, 0, 0)}, ["C1"]))
        self.assertFalse(s.legal({"U1": (2.25, 0, 0), "R1": (3, 0, 0)}, ["U1"]))
        far = self.search(BOARD.replace("(at -4 0)", "(at -8 0)"))
        self.assertTrue(far.legal({}, ["C1"]))
        self.assertFalse(far.legal({"C1": (-.25, 0, 0)}, ["C1"]))

    def test_the_block_shifts_as_one_piece(self):
        """Down towards J1, up to 10 mm; the parts keep their places to each other."""
        lay = self.search().shifts()[0]
        self.assertEqual(set(lay), set(REFS))
        self.assertEqual(len(set(lay.values())), 1)
        self.assertGreater(lay["U1"][1], 5)
        self.assertLessEqual(lay["U1"][1], 10)

    def test_a_part_in_the_way_steps_aside(self):
        """A pad that stays, right where R1 would land: R1 alone goes round it."""
        s = self.search(BOARD[:-1] + part("J4", 6, 8, (0, 0, "X")) + ")")
        lay = s._unstick({r: (0, 8, 0) for r in REFS})
        self.assertEqual((lay["U1"], lay["C1"]), ((0, 8, 0), (0, 8, 0)))
        self.assertNotEqual(lay["R1"], (0, 8, 0))
        self.assertTrue(s.legal(lay, REFS, roomy=False))

    def test_neighbours_of_a_fault_may_turn(self):
        self.search()
        b, none = Board(self.src / "b.kicad_pcb"), lambda net: []
        self.assertEqual(troubled(["7 DRC errors were there from the start"], b, REFS, none), set())
        self.assertEqual(troubled(["open: SIG: U1.2 at (2.0, 0.0) <-> R1.1 at (4.0, 0.0), 2.0 mm apart"], b, REFS, none), {"U1", "R1"})
        self.assertEqual(troubled(["open: OUT: J1.1 at (5.0, 14.0) <-> J1.1 at (5.0, 14.0)"], b, REFS, lambda net: ["track of X", "pad C1.2", "pad J2.1"]), {"C1"})
        self.assertEqual(troubled(["open: the GND pour is split: the piece on F.Cu at x -8.0 to -5.5, y -1.0 to 1.0 is cut off from the rest"], b, REFS, none), {"C1"})

    def tools(self, *more):
        (self.src / "b.kicad_pcb").write_text(BOARD[:-1] + "".join(more) + ")")
        return Tools(self.src, Spec(Scope(REFS, ["SIG", "OUT", "VCC", "GND"])))

    def test_a_tap_does_not_cross_the_chips_own_pins(self):
        """camera's U3.7: a track straight across pin 8 to C4 was the only thing tried, and the way round never came up."""
        chip = part("U9", 60, 0, (-.5, 0, "A"), (0, 0, "VP"), (.5, 0, "B")).replace("size 0.6 0.6", "size 0.35 1.25")
        t = self.tools(chip, part("C9", 61.6, 0, (0, 0, "VP")), '(segment (start 61.6 0) (end 61.6 1) (width 0.2) (layer "F.Cu") (net "VP"))',
                       '(segment (start 60 1.6) (end 60 2.5) (width 0.2) (layer "F.Cu") (net "VP"))')
        ends = [tap[0].points[1] for tap in t._taps(t.board, "VP", "2", "U9")]
        self.assertIn((60, 1.6), ends)
        self.assertNotIn((61.6, 0), ends)

    def test_stubs_the_router_clears_are_put_back(self):
        t = self.tools('(zone (net "GND") (layer "B.Cu"))', '(segment (start 40 0) (end 41 0) (width 0.2) (layer "F.Cu") (net "GND"))')
        stub, open_ = next(c for c in t.board.copper if c.net == "GND"), dict(unconnected_items=[dict(items=[dict(description="Pad 2 [GND] of C1 on F.Cu")])], violations=[])
        with t._scratch() as s, mock.patch.object(t, "_drc", lambda s: open_), mock.patch.object(t, "_tap", lambda *a: False), \
                mock.patch.object(t, "_rejoin", lambda s, net: s.write(s.board.without([c for c in s.board.copper if c.net == "GND"]))), \
                mock.patch("pcb_agent.tools.open_nets", lambda d: {"GND"}):
            self.assertEqual(t._join(s, "GND"), [("GND", "2", "C1")])
            self.assertEqual([c.points for c in s.board.copper], [stub.points])

    def test_tracks_that_wall_in_a_pour_pad_are_routed_after_it(self):
        """Only the block's own nets beside the open pad are lifted; if the pad stays open even so, the board stays as it was."""
        wall = '(segment (start -3 .8) (end -1 .8) (width 0.2) (layer "F.Cu") (net "%s"))'
        t = self.tools('(zone (net "GND") (layer "B.Cu"))', '(zone (net "VCC") (layer "B.Cu"))', wall % "SIG", wall.replace(" .8)", " -.8)") % "X", '(segment (start 20 5) (end 25 5) (width 0.2) (layer "F.Cu") (net "OUT"))')
        self.assertEqual(t._walls(t.board, [("GND", "2", "C1")]), [])
        at = [("VCC", "1", "U1")]
        self.assertEqual(t._walls(t.board, at), ["SIG"])
        for helps in (True, False):
            routed = []
            with mock.patch.object(t, "_join", lambda s, net: [] if helps and not any(c.net == "SIG" for c in s.board.copper) else at), \
                    mock.patch.object(t, "_route", lambda s, nets, *o: routed.append(nets)), mock.patch.object(t, "_kept", lambda *a: None), \
                    mock.patch.object(t, "_accept", lambda s, nets: (sorted(nets), len(s.board.copper))):
                before = len(t.board.copper)
                self.assertEqual(t.reroute_net("VCC"), (["SIG", "VCC"], before - 1) if helps else (["VCC"], before))
            self.assertEqual(routed, [["SIG"]] if helps else [])


if __name__ == "__main__":
    unittest.main()
