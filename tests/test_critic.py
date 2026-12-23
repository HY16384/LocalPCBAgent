"""The critic's patch rules, report and loop, with stand-ins for the model, the engine and KiCad."""
import base64
import json
import types
import unittest
from pathlib import Path

from pcb_agent import critic, manager
from pcb_agent.board import Board
from pcb_agent.project import copy_project
from pcb_agent.search import Layout
from pcb_agent.spec import Spec
from pcb_agent.tools import Tools
from tests import test_manager
from tests.test_manager import ANSWER, PARTS, Claude

CLEAN = dict(violations=[], unconnected_items=[])
ASK = dict(seen="", done=False, decouple=[], apart=[], keepout=[], route_first=[])


class CriticTest(unittest.TestCase):
    write, facts = test_manager.ManagerTest.write, test_manager.ManagerTest.facts

    def setUp(self):
        test_manager.ManagerTest.setUp(self)
        self.spec = manager.build(ANSWER, self.dir, self.facts())

    def test_patch_adds_and_never_loosens(self):
        a = dict(ASK, decouple=[dict(part="C2", serves="U2.1")], apart=[dict(a="FB", b="SW", mm=.8)], route_first=["FB"], keepout=[dict(x0=20, y0=5, x1=22, y1=7, why="")])
        new = critic.patch(self.spec, a, self.dir)
        self.assertEqual((new["decouple"], new["route_first"], new["scope"]["keepout"]), ({"C1": "U1.1", "C2": "U2.1"}, ["FB"], [[20, 5, 22, 7]]))
        self.assertEqual([r["mm"] for r in new["hard_constraints"]["apart"]], [.8])   # the same pair the other way round
        self.assertEqual(self.spec["decouple"], {"C1": "U1.1"})   # the old spec is still whole
        self.assertEqual(critic.patch(self.spec, dict(ASK, decouple=[dict(part="C2", serves="U2")]), self.dir)["route_first"], ["SW"])
        for why, bad in (("loosened", dict(apart=[dict(a="SW", b="FB", mm=.1)])), ("only name nets", dict(route_first=["/D"])), ("decouple", dict(decouple=[dict(part="C3", serves="U2")])),
                         ("two owners", dict(decouple=[dict(part="C2", serves="U2"), dict(part="C2", serves="U1")])),
                         ("outside the keepout", dict(keepout=[dict(x0=-99, y0=-99, x1=99, y1=99, why="")]))):
            with self.assertRaisesRegex(ValueError, why):
                critic.patch(self.spec, dict(ASK, **bad), self.dir)

    def test_report_names_the_capacitor_without_an_owner(self):
        r = critic.report(self.dir, self.spec, CLEAN, CLEAN)
        self.assertRegex(r, r"C1 serves U1.1: \d")
        self.assertRegex(r, r"C2 \(\+1V2\) has NO entry.*U2\.1")

    def test_pictures_go_inline_and_without_tools(self):
        c = Claude("not JSON", json.dumps(dict(ASK, decouple=[dict(part="C3", serves="U2")])), json.dumps(dict(ASK, decouple=[dict(part="C2", serves="U2")])))
        fr = manager.Frontier(self.dir / "u.jsonl", 9, run=c)
        look = lambda: critic.review(fr, self.dir, self.spec, self.facts(), CLEAN, CLEAN)
        self.assertIsNone(look()[1])   # both tries are used up
        self.assertEqual(look()[1]["decouple"]["C2"], "U2")
        for k in c.sent:
            self.assertEqual((k["cmd"][k["cmd"].index("--tools") + 1], k["cmd"][k["cmd"].index("--input-format") + 1]), ("", "stream-json"))
            text, *images = json.loads(k["input"])["message"]["content"]
            self.assertIn("SUPPLY CAPACITORS", text["text"])
            self.assertEqual(len(images), 2)
            self.assertTrue(all(base64.b64decode(i["source"]["data"]).startswith(b"\x89PNG") for i in images))

    def test_a_new_owner_is_tried_as_one_move_first(self):
        t = Tools(self.dir, Spec.parse(critic.patch(self.spec, dict(ASK, decouple=[dict(part="C2", serves="U2")]), self.dir)))
        p = Layout(seconds=0, nudge=["C2", "C1"])
        p.tools, best = t, (0, 0, 0, 0, 1.)
        see = lambda score=best, results=(): p.act(dict(results=list(results), score=score, best=best, suspects=[], problems=[]))
        self.assertEqual(see(), ("place_near", {"ref": "C2", "pad": "U2.1"}))   # the nearest pin of an owner given without one
        self.assertEqual(see(results=[dict(ok=True)])[0], "submit")
        self.assertEqual(see((0, 1, 0, 0, 1.))[0], "revert")   # it left something open: back before the next one
        self.assertEqual(see(), ("place_near", {"ref": "C1", "pad": "U1.1"}))
        self.assertFalse(p.nudge)

    def test_loop_keeps_the_best_board_and_its_spec(self):
        """Round 1 finds nothing better: board and spec stay, and round 2 hears what was tried. Round 2 does; round 3 goes on from there and is done."""
        first, second = dict(ASK, route_first=["FB"]), dict(ASK, decouple=[dict(part="C2", serves="U2")])
        c = Claude(*map(json.dumps, (first, second, dict(ASK, done=True))))
        ran, seeds = [], []

        def engine(folder, out, spec, start_drc, seconds, seed, nudge):
            ran.append((Path(folder), spec, nudge))
            seeds.append(seed)
            copy_project(folder, out / "best")
            board = out / "best/b.kicad_pcb"
            board.write_text(board.read_text() + "\n" * len(ran))
            return (0, 0, 0, 0, 100), (0, 0, 0, 0, 100 if len(ran) == 1 else 90)
        out = self.dir / "out"
        log = critic.improve(manager.Frontier(self.dir / "u.jsonl", 9, run=c), self.dir, self.spec, self.facts(), CLEAN, out, lambda pcb: CLEAN, rounds=3, run=engine)
        self.assertEqual([r.get("kept") for r in log], [False, True, None])
        self.assertEqual([f for f, *_ in ran], [self.dir, self.dir])   # round 2 starts from the first board again
        self.assertEqual((ran[1][1]["route_first"], ran[1][1]["decouple"]["C2"]), (["SW"], "U2"))
        self.assertEqual([n for *_, n in ran], [[], ["C2"]])
        self.assertEqual(len(set(seeds)), 2)   # a round with much the same spec must not lay out the same boards again
        told = [json.loads(k["input"])["message"]["content"][0]["text"] for k in c.sent]
        self.assertEqual(["ALREADY TRIED" in t for t in told], [False, True, False])
        self.assertEqual(json.loads((out / "spec.json").read_text()), ran[1][1])
        self.assertEqual((out / "best/b.kicad_pcb").read_text(), (out / "round2/best/b.kicad_pcb").read_text())
        out, spent = self.dir / "out2", manager.Frontier(self.dir / "u.jsonl", 3, run=c)
        self.assertEqual(critic.improve(spent, self.dir, self.spec, self.facts(), CLEAN, out, lambda pcb: CLEAN, run=engine)[0]["answer"], "3 of 3 calls are used")
        self.assertTrue((out / "best/b.kicad_pcb").exists())

    def test_a_keepout_the_better_board_ignores_is_dropped(self):
        """The polish improved the tracks but no part left the first box: that box goes, the empty one and the net order stay, and round 2 hears of it."""
        x, y = Board(self.dir / "b.kicad_pcb").poses["C2"][:2]
        inside, empty = [x - 1, y - 1, x + 1, y + 1], [20, 5, 22, 7]
        ask = dict(ASK, route_first=["FB"], keepout=[dict(zip(("x0", "y0", "x1", "y1"), k), why="") for k in (inside, empty)])
        c = Claude(json.dumps(ask), json.dumps(dict(ASK, done=True)))

        def engine(folder, out, *_):
            copy_project(folder, out / "best")
            return (0, 0, 0, 0, 100), (0, 0, 0, 0, 90)
        out = self.dir / "out"
        log = critic.improve(manager.Frontier(self.dir / "u.jsonl", 9, run=c), self.dir, self.spec, self.facts(), CLEAN, out, lambda pcb: CLEAN, run=engine)
        self.assertEqual((log[0]["kept"], log[0]["unmet"]), (True, [inside]))
        spec, told = json.loads((out / "spec.json").read_text()), json.loads(c.sent[1]["input"])["message"]["content"][0]["text"]
        self.assertEqual((spec["scope"]["keepout"], spec["route_first"]), ([empty], ["FB"]))
        self.assertIn(json.dumps(dict(keepout=[inside]))[:-1], told)
        self.assertIn("ALREADY TRIED", told)


if __name__ == "__main__":
    unittest.main()
