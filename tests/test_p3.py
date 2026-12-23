import json, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
sys.path[:0] = [str(Path(__file__).resolve().parent.parent / "scripts")]


class Ended(unittest.TestCase):
    def test_a_draft_cut_off_by_an_error_is_told_from_a_finished_one(self):
        from p3_arms import WHOLE, ended
        log = lambda reason: [dict(type="control", tool="escalate", args=dict(reason=reason)), dict(type="transaction"), dict(type="finish", stop="escalate")]
        self.assertIn(ended(log("done")), WHOLE)
        self.assertIn(ended(log("30 requests are used")), WHOLE)
        self.assertIn(ended([dict(type="finish", stop="time")]), WHOLE)
        self.assertNotIn(ended(log("claude -p failed: usage limit")), WHOLE)
        self.assertNotIn(ended(log("125 of 125 calls are used")), WHOLE)


class Step4(unittest.TestCase):
    def test_owners_follow_the_spec_only_where_the_rubric_leaves_a_choice(self):
        from p3_arms import RUBRIC, owners
        base = RUBRIC["nrf-core"]["decouple"]
        self.assertEqual(owners("nrf-core", {}), base)
        swapped = {"C10": "U5.40", "C15": "U5.8", "C16": "U5.18", "C17": "U5.30", "C22": "U5.38", "C7": "U5.9"}
        self.assertEqual(owners("nrf-core", swapped), {**base, **swapped})
        got = owners("nrf-core", {"C10": "U5.8", "C15": "U5.8", "C16": "U5.8", "C19": "U5.27"})   # two on one pin, and a pin on another net
        self.assertEqual((got["C10"], got["C19"], sorted(got[c] for c in ("C10", "C15", "C16", "C17"))), ("U5.8", "U5.1", ["U5.18", "U5.30", "U5.40", "U5.8"]))
        self.assertEqual(owners("protector", {"C20": "U4.2", "C17": "U4.9"}), {"C20": "U4.1", "C22": "U4.2"})

    def test_errors_count_from_the_scattered_start(self):
        """An error the designer's board has and the start has not is an added one."""
        import p3_arms
        bad = lambda n: dict(unconnected_items=[], violations=[dict(type="hole", severity="error", items=[dict(description=f"hole {i}")]) for i in range(n)])
        seen = lambda p: bad(211 if p == "start" else 213)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.multiple(
                p3_arms, look=lambda t: ("start", None), board_file=lambda p: p, drc=mock.Mock(side_effect=seen), Board=mock.DEFAULT, routing_cost=lambda b: 0,
                reference=lambda t: dict(nets=[]), rubric=lambda t, k: None, score=lambda b, d, s, start: (len(d["violations"]) - len(start["violations"]), 0, 0, 0, 0),
                place=lambda t, k, a: Path(tmp) / a, copy_project=mock.DEFAULT, critic=mock.DEFAULT) as m:
            s, said, _, kept = p3_arms.results("nrf-core", 0)
            self.assertEqual((s["engine"][0], len(said["engine"]), kept), (2, 3, "routing"))   # both new ones in words, and how many are old
            (Path(tmp) / "engine").mkdir()
            (Path(tmp) / "spec.json").write_text("{}")
            p3_arms.job("nrf-core", "engine", 0)
            self.assertEqual({len(c.args[3]["violations"]) for c in m["critic"].engine.call_args_list}, {211})

    def test_a_pour_outlined_with_arcs_keeps_its_outline(self):
        from pcb_agent.board import Board
        with tempfile.TemporaryDirectory() as tmp:
            (p := Path(tmp) / "b.kicad_pcb").write_text('(kicad_pcb (zone (net "V") (layer "F.Cu") (polygon (pts (xy 0 0) (arc (start 1 0) (mid 2 1) (end 1 2)) (xy 0 2)))))')
            self.assertEqual(Board(p).pours, [("V", ["F.Cu"], [(0, 0), (1, 0), (2, 1), (1, 2), (0, 2)])])

    def test_a_demo_is_copied_with_its_sheets_and_repaired_once(self):
        import b2_blocks
        pcb = ('(kicad_pcb (footprint "a" (layer "B.Cu") (at 5 5 90) (pad "1" smd rect (at 1 0 90) (size 2 1)))(footprint "b" (layer "F.Cu") (at 0 0) (fp_line (layer "F.CrtYd")))'
               '(zone (net 1) (attr (teardrop (type padvia))) (x ")"))(zone (net 2)))')
        with tempfile.TemporaryDirectory() as tmp, mock.patch.multiple(b2_blocks, ROOT=Path(tmp) / "root", DEMOS=Path(tmp), FRESH={"t": ("board",), "u": ("other",)},
                FRESH_BOARDS={"board": ("d/x", dict(clearance=.1), {}), "other": ("d/x", {}, {})}, MINIMUMS={"board": dict(min_track_width=.15)},
                REDRAW={"board": b2_blocks.courtyards, "other": b2_blocks.no_teardrops}):
            (Path(tmp) / "d/sch").mkdir(parents=True)
            for name, text in {"x.kicad_pcb": pcb, "x.kicad_sch": "", "sch/sub.kicad_sch": "", "y.kicad_pcb": "",
                               "x.kicad_pro": json.dumps(dict(net_settings=dict(classes=[dict(clearance=.2)]), board=dict(design_settings=dict(rules={}, rule_severities={}))))}.items():
                (Path(tmp) / "d" / name).write_text(text)
            src, bare = b2_blocks.source("t"), b2_blocks.source("u")
            self.assertEqual(sorted(p.name for p in src.iterdir()), ["sub.kicad_sch", "x.kicad_pcb", "x.kicad_pro", "x.kicad_sch"])
            text, pro = (src / "x.kicad_pcb").read_text(), json.loads((src / "x.kicad_pro").read_text())
            self.assertIn('(start -0.250 -0.750) (end 2.250 0.750)', text)   # the pad's angle is the part's own, so it lies along the part
            self.assertEqual((text.count("B.CrtYd"), text.count("F.CrtYd"), text.count("(zone")), (1, 1, 2))
            self.assertEqual((pro["net_settings"]["classes"][0]["clearance"], pro["board"]["design_settings"]["rules"]), (.1, dict(min_track_width=.15)))
            self.assertEqual(((bare / "x.kicad_pcb").read_text().count("(zone"), (bare / "x.kicad_pcb").read_text().count("teardrop")), (1, 0))
            self.assertFalse([p for p in src.parent.iterdir() if p.suffix == ".new"])


if __name__ == "__main__":
    unittest.main()
