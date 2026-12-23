"""The Manager's facts, rule baseline, validator and model call. Needs neither KiCad nor the network."""
import json
import re
import tempfile
import types
import unittest
from pathlib import Path

from pcb_agent import manager
from pcb_agent.spec import Spec


def part(ref, x, y, pads, value="", more=""):
    return (f'(footprint "lib:F" (layer "F.Cu") (at {x} {y}) (property "Reference" "{ref}") (property "Value" "{value}") {more}'
            + "".join(f'(pad "{i}" smd rect (at {i} 0) (size 0.4 0.4) (layers "F.Cu") (net "{n}"))' for i, n in enumerate(pads, 1)) + ")")


# U1 is a converter: 1 in, 2 switch, 3 feedback, 4 ground. U2 is a chip outside the block on its output rail +1V2.
PARTS = [part("U1", 10, 10, ["+5V", "SW", "FB", "GND"]), part("U2", 40, 10, ["+1V2", "+1V2", "/D", "GND"]), part("J1", 0, 30, ["+5V", "/D", "GND"]),
         part("L1", 14, 10, ["SW", "+1V2"]), part("C1", 8, 14, ["+5V", "GND"], "10uF"), part("C2", 16, 14, ["+1V2", "GND"], "22uF"), part("C3", 42, 14, ["+1V2", "GND"], "100nF"),
         part("R1", 12, 16, ["+1V2", "FB"]), part("R2", 12, 18, ["FB", "GND"]), part("C9", 60, 60, ["/X", "GND"])]
SCH = "(kicad_sch " + "".join(f'(symbol (at {x} {y} 0) (property "Reference" "{r}"))' for r, x, y in (
    ("U1", 50, 50), ("U2", 150, 50), ("J1", 0, 100), ("L1", 60, 50), ("C1", 40, 50), ("C2", 70, 50), ("C3", 140, 50), ("R1", 60, 60), ("R2", 60, 70))) + ")"
ANSWER = dict(why="", allowed_refs=["U1", "L1", "C1", "C2", "R1", "R2"], decouple=[dict(part="C1", serves="U1.1")],
              net_width=[dict(nets=["+5V", "+1V2", "SW"], min_width_mm=.3, neck_width_mm=.2, max_neck_mm=2)], no_width_rule=[], diff_pair=[], no_pair_rule=[],
              apart=[dict(a="SW", b="FB", mm=.5)], route_first=["SW"])


class Claude:
    """Stands in for running `claude -p`: each reply is the text it answers with."""
    def __init__(self, *replies, model=manager.MODEL, tools=()):
        self.replies, self.sent, self.model, self.tools = list(replies), [], model, list(tools)

    def __call__(self, cmd, **k):
        self.sent.append(dict(k, cmd=cmd))
        rows = [dict(type="system", subtype="init", tools=self.tools, mcp_servers=[]), dict(type="assistant", message=dict(model=self.model)),
                dict(type="result", is_error=False, num_turns=1, result=self.replies.pop(0), usage={}, total_cost_usd=.05, duration_ms=1)]
        return types.SimpleNamespace(stdout="\n".join(map(json.dumps, rows)), stderr="", returncode=0)


class ManagerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / "p"
        self.dir.mkdir()
        self.write(PARTS)
        (self.dir / "b.kicad_sch").write_text(SCH)
        (self.dir / "b.kicad_pro").write_text(json.dumps(dict(board=dict(design_settings=dict(rules=dict(min_track_width=.1))),
                                                              net_settings=dict(classes=[dict(name="Default", track_width=.2, clearance=.15)]))))

    def write(self, parts, more=""):
        (self.dir / "b.kicad_pcb").write_text('(kicad_pcb (layers (0 "F.Cu" signal) (2 "B.Cu" signal)) ' + "\n".join(parts) + more + ")")

    def facts(self):
        return manager.facts(self.dir, ["U1"])

    def test_a_chip_that_stays_brings_its_small_parts_and_shows_its_pins(self):
        f = manager.facts(self.dir, ["U1"], ["U2"])
        self.assertNotIn("U2", f["movable"])
        self.assertIn("C3", f["movable"])
        self.assertIn("U2, which stays", manager.text(f))
        self.assertIn("at 40.0, 10.0: 1/2=+1V2 3=/D 4=GND", manager.text(f))
        self.assertRaises(ValueError, manager.build, dict(ANSWER, allowed_refs=["U1", "U2"]), self.dir, f)
        self.assertNotIn("stays:", manager.text(self.facts()))
        self.assertRaises(ValueError, manager.facts, self.dir, ["U1"], ["U7"])

    def test_facts_do_not_depend_on_where_movable_parts_stand(self):
        """A finished board's placement is the designer's answer: neither the model nor the rule may see it, chosen or not."""
        f = self.facts()
        self.assertEqual(list(f["movable"]), ["U1", "C1", "C2", "C3", "L1", "R1", "R2"])   # C3 too, on the rail behind L1; not C9
        self.write([re.sub(r"\(at \d+ \d+\)", f"(at {70 + 3 * i} {80 - i} 90)", p, count=1) if any(f'"{r}"' in p for r in f["movable"]) else p for i, p in enumerate(PARTS)])
        self.assertEqual(self.facts(), f)
        self.assertEqual(set(f["fixed"]), {"U2", "J1"})
        self.assertEqual(f["movable"]["C3"]["drawn_beside"][0], ["U2", 10])

    def test_macos_metadata_files_are_not_boards(self):
        (self.dir / "._b.kicad_pcb").write_bytes(b"\0\5")
        (self.dir / "._b.kicad_sch").write_bytes(b"\0\xff")
        self.facts()

    def test_rule_reads_the_circuit(self):
        a = manager.rule(self.facts())
        self.assertEqual(sorted(a["allowed_refs"]), ["C1", "L1", "R1", "R2", "U1"])   # C2 is on U2's rail and shares nothing else with U1: the rule cannot know
        self.assertEqual(a["decouple"], [dict(part="C1", serves="U1.1")])
        self.assertEqual({n for r in a["net_width"] for n in r["nets"]}, {"+5V", "+1V2"})
        manager.build(a, self.dir, self.facts())

    def test_build_derives_nets_and_boxes(self):
        spec = manager.build(ANSWER, self.dir, self.facts())
        s = Spec.parse(spec).scope
        self.assertEqual(s.allowed_nets, ["+1V2", "+5V", "FB", "GND", "SW"])
        self.assertTrue(s.holds((8, 14)) and not s.holds((40, 10)) and s.inside((43, 10)))   # parts stay near the block; tracks reach U2

    def test_build_says_what_is_wrong(self):
        f, bad = self.facts(), lambda **k: dict(ANSWER, **k)
        for why, a in (("may not move", bad(allowed_refs=["U1", "U2"])), ("seeds", bad(allowed_refs=["C1"])), ("two owners", bad(decouple=[dict(part="C1", serves="U1"), dict(part="C1", serves="U2")])),
                       ("only name nets", bad(route_first=["/D"])), ("decouple", bad(decouple=[dict(part="C1", serves="U1.3")])), ("power nets", bad(net_width=[])),
                       ("neck_width", bad(net_width=[dict(nets=["+5V", "+1V2"], min_width_mm=.3, neck_width_mm=.05, max_neck_mm=1)]))):
            with self.assertRaisesRegex(ValueError, why):
                manager.build(a, self.dir, f)

    def test_locked_nets_and_fitted_pours_stay_out(self):
        f = self.facts()
        self.write(PARTS, '(segment (start 0 0) (end 1 0) (width 0.2) (layer "F.Cu") (net "FB") (locked yes))')
        with self.assertRaisesRegex(ValueError, "locked tracks.*FB.*R1"):
            manager.build(ANSWER, self.dir, f)
        zone = lambda layer, n: f'(zone (net "SW") (layer "{layer}") (polygon (pts {" ".join(f"(xy {i} {i * i})" for i in range(n))})))'
        for zones, frozen in ((zone("F.Cu", 6), [("U1", "SW")]), (zone("F.Cu", 4), []), (zone("F.Cu", 6) + zone("In1.Cu", 4), []), (zone("B.Cu", 6), [])):   # a rectangle, a plane or a pour on the other side is not fitted to it
            self.write(PARTS, zones)
            self.assertEqual(manager.frozen_pours(manager.Board(self.dir / "b.kicad_pcb"), ["U1", "L1"]), frozen)

    def test_benchmark_parts_replace_the_answers_own(self):
        a = dict(ANSWER, decouple=[*ANSWER["decouple"], dict(part="C2", serves="U2")])
        spec = manager.build(a, self.dir, self.facts(), ["U1", "R1", "R2", "C1"])
        self.assertEqual((spec["scope"]["allowed_refs"], spec["decouple"]), (["U1", "R1", "R2", "C1"], {"C1": "U1.1"}))

    def test_a_refused_answer_is_corrected_without_history(self):
        led, wrong = self.dir / "u.jsonl", dict(ANSWER, route_first=["/D"])
        c = Claude(json.dumps(wrong), "I cannot say.", json.dumps(dict(ANSWER, apart="none")), f"```json\n{json.dumps(ANSWER)}\n```")
        m = manager.Frontier(led, 9, run=c)
        answer, spec, tries = m.spec(self.dir, self.facts(), task="t")
        self.assertEqual((answer, len(tries), m.calls()), (ANSWER, 4, 4))   # a useless reply counts too
        self.assertIn("only name nets", c.sent[1]["input"])
        self.assertIn("apart must be a array", tries[2]["error"])
        for k in c.sent:
            self.assertEqual(k["cmd"][k["cmd"].index("--tools") + 1], "")
            self.assertNotIn("--resume", k["cmd"])
            self.assertFalse(Path(k["cwd"]).exists())   # an empty folder of its own

    def test_the_cap_and_a_session_with_tools_stop_everything(self):
        led = self.dir / "u.jsonl"
        c = Claude(*[json.dumps(ANSWER)] * 3)
        manager.Frontier(led, 1, run=c).ask("", "", manager.SCHEMA)
        with self.assertRaises(manager.CapReached):   # a new object, the same ledger
            manager.Frontier(led, 1, run=c).ask("", "", manager.SCHEMA)
        self.assertEqual(len(c.sent), 1)
        with self.assertRaisesRegex(RuntimeError, "had tools"):
            manager.Frontier(led, 9, run=Claude("{}", tools=["Bash"])).ask("", "", manager.SCHEMA)
        with self.assertRaisesRegex(manager.NoAnswer, "answered by"):
            manager.Frontier(led, 9, run=Claude("{}", model="other")).ask("", "", manager.SCHEMA)


if __name__ == "__main__":
    unittest.main()
