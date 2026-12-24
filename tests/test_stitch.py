"""The last step: what is open joins its pour, whatever the DRC dislikes is taken back, and the board that went in stays as it was. Needs no KiCad."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pcb_agent import evaluate, stitch
from pcb_agent.board import Board, inside
from pcb_agent.project import board_file

LAYERS = '(layers\n  (0 "F.Cu" signal)\n  (2 "B.Cu" signal))'
box = lambda x0, y0, x1, y1: " ".join(f"(xy {x} {y})" for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)))
pour = lambda layer, *pieces: f'(zone (net "GND") (layer "{layer}") (polygon (pts {box(0, 0, 30, 20)}))' + "".join(f'(filled_polygon (layer "{layer}") (pts {box(*p)}))' for p in pieces) + ")"
PAD = '(footprint "l:R" (layer "F.Cu") (at 25 10) (property "Reference" "R1") (pad "1" smd rect (at 0 0) (size .5 .5) (layers "F.Cu") (net "GND")))'
WALL = '(segment (start 5 2) (end 5 8) (width 0.2) (layer "B.Cu") (net "SIG"))'
SPLIT = [pour("F.Cu", (2, 2, 8, 8), (10, 0, 30, 20)), pour("B.Cu", (0, 0, 30, 20)), '(via (at 20 15) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "GND"))']
ZONES = dict(items=[dict(description="Zone [GND] on F.Cu, priority 0", pos=dict(x=0, y=0))] * 2)
OPEN = dict(items=[dict(description="Pad 1 [GND] of R1 on F.Cu", pos=dict(x=25, y=10)), ZONES["items"][0]])
SIGNAL = dict(items=[dict(description="Track [SIG] on F.Cu, length 1 mm", pos=dict(x=5, y=2))] * 2)


class StitchTest(unittest.TestCase):
    def run_on(self, blocks, spoils=lambda new: []):
        """Stitches a board whose DRC finds the left piece loose until a GND via stands in it, R1 open until copper reaches it, and SIG open always."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        src, out = Path(tmp.name) / "in", Path(tmp.name) / "out"
        src.mkdir()
        (src / "b.kicad_pcb").write_text("(kicad_pcb " + "\n".join([LAYERS, WALL, *blocks]) + ")")
        (src / "b.kicad_pro").write_text("{}")
        old = Board(board_file(src))

        def drc(pcb, save=False):
            b = Board(pcb)
            vias = [c.points[0] for c in b.copper if c.net == "GND" and c.kind == "via"]
            loose = [ZONES] * (not any(inside(v, [(2, 2), (8, 2), (8, 8), (2, 8)]) for v in vias))
            pad = [OPEN] * (bool(b.pads["GND"]) and not any(c.net == "GND" and c.kind != "via" for c in b.copper))
            return dict(unconnected_items=[*loose, *pad, SIGNAL], violations=[dict(type=t, severity=s, items=[]) for t, s in spoils([c for c in b.copper if c not in old.copper])])
        with mock.patch.object(stitch, "drc", drc), mock.patch.object(evaluate, "drc", drc):
            before = (src / "b.kicad_pcb").read_bytes()
            r = stitch.stitch(src, out)
            self.assertEqual((src / "b.kicad_pcb").read_bytes(), before)
        return r, Board(board_file(out)), old

    def test_a_loose_piece_and_an_open_pad_are_joined(self):
        r, b, _ = self.run_on([*SPLIT, PAD])
        self.assertEqual((r["before"], r["after"], r["other_open"], r["left"]), (2, 0, 1, []))   # the open signal is not its job
        (x, y), = [v for _, v in r["vias"] if v[0] < 10]
        self.assertTrue(2 < x < 8 and 2 < y < 8 and abs(x - 5) > .5)   # in the piece, and clear of SIG on the back
        self.assertEqual(r["tracks"], 1)

    def test_what_the_drc_dislikes_is_taken_back(self):
        for bad in (("clearance", "error"), ("starved_thermal", "error"), ("starved_thermal", "warning")):
            r, b, old = self.run_on(SPLIT, lambda new: [bad] * bool(new))
            self.assertEqual((r["before"], r["after"], r["vias"], b.copper), (1, 1, [], old.copper), bad)

    def test_no_copper_of_the_net_on_another_layer_no_via(self):
        r, b, old = self.run_on([SPLIT[0], SPLIT[2]])
        self.assertEqual((r["after"], b.copper), (1, old.copper))


if __name__ == "__main__":
    unittest.main()
