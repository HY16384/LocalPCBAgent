"""The one command, stage by stage, with stand-ins for Claude, the engine, KiCad and stitching. A board's faults are texts drawn on it."""
import json
import re
import shutil
import types
import unittest
from pathlib import Path
from unittest import mock

from pcb_agent import loop, manager, pipeline, reviewer
from pcb_agent.__main__ import main
from pcb_agent.board import Board, unlock
from pcb_agent.pipeline import Job, Private, Stop
from pcb_agent.project import board_file, copy_project
from pcb_agent.spec import Classes, Spec, hole_gap
from pcb_agent.tools import Tools
from tests import test_manager
from tests.test_manager import ANSWER, PARTS, Claude

LOCKED = '(segment (start 11 10) (end 14 16) (width 0.2) (locked yes) (layer "F.Cu") (net "FB"))(via (at 14 16) (size 0.6) (drill 0.3) (locked yes) (layers "F.Cu" "B.Cu") (net "/D"))'
ISSUE = dict(kind="stranded_part", parts=["R1"], nets=["FB"], wrong="far", fix="move it")
PASS, FIX = dict(seen="s", verdict="pass", issues=[]), dict(seen="s", verdict="fix", issues=[ISSUE])
CHOICE = lambda better, *issues: dict(seen="s", better=better, why="w", issues=list(issues))
mark = lambda text: f'(gr_text "{text}" (at 0 0) (layer "F.SilkS"))'


def drc(pcb, save=False):
    """open:NET and bad:N drawn on the board are what the DRC finds."""
    said = re.findall(r'\(gr_text "(open|bad):([^"]*)"', Path(pcb).read_text())
    return dict(unconnected_items=[dict(items=[dict(description=f"Pad 1 [{n}] of U1 on F.Cu")] * 2) for k, n in said if k == "open"],
                violations=[dict(type="clearance", severity="error", items=[dict(description=n)]) for k, n in said if k == "bad"])


class PipelineTest(unittest.TestCase):
    write = test_manager.ManagerTest.write

    def setUp(self):
        test_manager.ManagerTest.setUp(self)
        self.out, self.edits, self.stitched, self.said, self.runs = self.dir.parent / "out", [], [], [], []
        test = self

        class Harness:
            """Draws the next thing in `edits`; ("cut", text) also ends the conversation as a used-up cap would."""
            def __init__(self, src, run, limits, spec, start_drc, newest=False):
                self.src, self.run_dir, self.newest = src, run, newest

            def run(self, policy):
                e = test.edits.pop(0)
                test.runs.append((str(self.src.relative_to(test.out)), policy.turns, self.newest))
                pcb, cut = copy_project(self.src, self.run_dir / "best"), isinstance(e, tuple)
                pcb.write_text(e(pcb.read_text()) if callable(e) else pcb.read_text()[:-1] + mark(e[1] if cut else e) + ")")
                rows = [dict(type="edit", tool="place_at", args={}, requests=3), dict(type="control", tool="escalate", args=dict(reason=e[0] if cut else "done"), requests=0), dict(type="finish")]
                (self.run_dir / "log.jsonl").write_text("\n".join(map(json.dumps, rows)))
                return dict(stop="escalate")

        def cleanup(draft, out, *_):
            copy_project(draft, out / "best")

        def join(board, out, spec):
            copy_project(board, out)
            self.stitched.append(board_file(board).read_text())
            return dict(before=0, after=0, vias=[], tracks=0, left=[])
        talk = lambda *_, **k: types.SimpleNamespace(frontier=types.SimpleNamespace(model="m"), close=lambda: None)
        for obj, name, new in ((pipeline, "Harness", Harness), (pipeline, "cleanup", cleanup), (pipeline, "stitch", join), (pipeline, "drc", drc), (reviewer, "drc", drc),
                               (pipeline.manager, "Talk", talk), (pipeline, "REVIEW_STARTS_FIXES", True), (pipeline, "WORDS", self.dir.parent / "words.txt")):
            p = mock.patch.object(obj, name, new)
            p.start()
            self.addCleanup(p.stop)

    def job(self, *replies, **k):
        self.claude = Claude(*(json.dumps(r) for r in replies))
        fr = manager.Frontier(self.out / "calls.jsonl", k.pop("max_calls", 60), run=self.claude, guard=pipeline.guard)
        return Job(self.dir, self.out, ["U1"], frontier=fr, say=self.said.append, **k)

    def drawn(self):
        """What is drawn on the board that went into stitching."""
        return re.findall(r'\(gr_text "([^"]*)"', self.stitched[-1])

    # --- the gate ---

    def test_a_pass_goes_straight_to_stitching(self):
        self.edits = ["draft"]
        src = (self.dir / "b.kicad_pcb").read_bytes()
        self.assertEqual(self.job(ANSWER, PASS).run(), self.out / "stitched/best")
        self.assertEqual((self.drawn(), len(self.claude.sent)), (["draft"], 2))
        self.assertFalse((self.out / "refined").exists())
        self.assertEqual((self.dir / "b.kicad_pcb").read_bytes(), src)
        self.assertEqual({p.name for p in self.out.iterdir() if p.is_dir()}, {"start", "draft", "routed", "stitched"})
        self.job().run()   # again: nothing is paid for or stitched twice
        self.assertEqual((len(self.claude.sent), len(self.stitched)), (0, 1))

    def test_a_refused_fix_leaves_the_board_from_before_it(self):
        """The reviewer prefers the old board, whichever letter it has: that one is stitched, byte for byte, and no second round starts."""
        for draw, old in ((.1, "X"), (.9, "Y")):
            shutil.rmtree(self.out, ignore_errors=True)
            self.edits = ["draft", "fix"]
            with mock.patch.object(reviewer.compare, "__defaults__", (lambda: draw,)):
                self.job(ANSWER, FIX, CHOICE(old, ISSUE), rounds=2).run()
            r = json.loads((self.out / "refined/1/done.json").read_text())
            self.assertEqual((r["kept"], self.drawn()), (False, ["draft"]))
            self.assertEqual(self.stitched[-1], board_file(self.out / "routed/best").read_text())
            self.assertEqual(json.loads((self.out / "result.json").read_text())["board"], "routed/best")
            self.assertTrue((self.out / "refined/1/best").exists())   # still there to look at
            self.assertNotIn("before", self.claude.sent[-1]["input"][:10 ** 6].split("REPORT ON")[1])   # it is not told which is which

    def test_a_better_board_is_kept_and_the_cost_has_no_say(self):
        long = lambda t: t[:-1] + mark("fix") + '(segment (start 0 0) (end 900 0) (width 0.3) (layer "F.Cu") (net "FB")))'
        self.edits = ["draft", long]
        with mock.patch.object(reviewer.compare, "__defaults__", (lambda: .1,)):
            self.job(ANSWER, FIX, CHOICE("Y")).run()
        self.assertEqual(self.drawn(), ["draft", "fix"])
        self.assertEqual(self.runs, [("start", 30, False), ("routed/best", 8, True)])
        self.assertEqual(json.loads((self.out / "stitched/done.json").read_text())["board"], "refined/1/best")

    def test_same_or_no_answer_keeps_the_old_board(self):
        for replies in ([CHOICE("same", ISSUE)], ["no", "no"]):
            shutil.rmtree(self.out, ignore_errors=True)
            self.edits = ["draft", "fix"]
            self.job(ANSWER, FIX, *replies).run()
            self.assertEqual(self.drawn(), ["draft"])

    def test_more_faults_of_any_kind_refuse_a_fix_without_asking(self):
        """An open net closed at the price of a new error is refused too."""
        self.edits = ["open:FB", lambda t: t.replace("open:FB", "bad:1")]
        self.job(ANSWER, PASS).run()
        self.assertEqual((self.drawn(), len(self.claude.sent)), (["open:FB"], 2))
        self.assertIn("more faults", json.loads((self.out / "refined/1/done.json").read_text())["why"])

    def test_fewer_faults_win_without_asking(self):
        self.edits = ["open:FB", lambda t: t.replace("open:FB", "closed")]
        self.job(ANSWER, PASS).run()   # the reviewer sees no fault, the DRC does
        self.assertEqual((self.drawn(), len(self.claude.sent)), (["closed"], 2))

    def test_rounds_are_capped(self):
        for rounds in (0, 1, 2):
            shutil.rmtree(self.out, ignore_errors=True)
            self.edits = ["draft", "a", "b", "c"]
            with mock.patch.object(reviewer.compare, "__defaults__", (lambda: .1,)):
                self.job(ANSWER, FIX, CHOICE("Y", ISSUE), CHOICE("Y", ISSUE), CHOICE("Y", ISSUE), rounds=rounds).run()
            self.assertEqual(self.drawn(), ["draft", "a", "b"][:rounds + 1])

    def test_a_reviewer_that_only_reports_starts_no_fix(self):
        """As it is by default. A fault of Tier 1 still starts one, without the reviewer's wishes."""
        with mock.patch.object(pipeline, "REVIEW_STARTS_FIXES", False):
            self.edits = ["draft"]
            self.job(ANSWER, FIX).run()
            self.assertEqual(self.drawn(), ["draft"])
            self.assertTrue(any("it would change R1, FB" in s for s in self.said))
            shutil.rmtree(self.out)
            self.edits = ["open:FB", lambda t: t.replace("open:FB", "closed")]
            self.job(ANSWER, FIX).run()
            self.assertEqual(self.drawn(), ["closed"])
            self.assertEqual(len(json.loads((self.out / "refined/1/ask.json").read_text())["todo"]), 1)

    # --- stopping and going on ---

    def test_pause_then_a_fix_by_the_user(self):
        self.edits = ["draft", "mine"]
        self.assertIsNone(self.job(ANSWER, PASS).run(pause=True))
        self.assertFalse(self.stitched)
        self.job().run(fix="Put C1 beside U1.1")
        self.assertEqual((self.drawn(), len(self.claude.sent)), (["draft", "mine"], 0))   # nobody else decides about it
        self.edits = ["bad:2"]
        self.job().run(fix="Closer still")   # stitched already: the refused fix changes nothing
        self.assertEqual(json.loads((self.out / "stitched/done.json").read_text())["board"], "refined/1/best")

    def test_a_cut_off_draft_goes_on_from_its_best_board(self):
        self.edits = [("4 of 4 calls are used", "half"), "whole"]
        with self.assertRaisesRegex(Stop, "4 of 4 calls"):
            self.job(ANSWER).run()
        self.assertFalse((self.out / "draft/done.json").exists())
        self.job(PASS).run()
        self.assertEqual(self.runs, [("start", 30, False), ("draft/run1/best", 27, False)])   # with the requests it has left
        self.assertEqual(self.drawn(), ["half", "whole"])

    def test_a_cap_reached_at_the_comparison_costs_no_second_edit(self):
        self.edits = ["draft", "fix"]
        with self.assertRaises(manager.CapReached):
            self.job(ANSWER, FIX, max_calls=2).run()
        self.assertFalse(self.edits)
        with mock.patch.object(reviewer.compare, "__defaults__", (lambda: .1,)):
            self.job(CHOICE("Y")).run()
        self.assertEqual((self.drawn(), len(self.claude.sent)), (["draft", "fix"], 1))

    def test_a_killed_run_leaves_its_best_board(self):
        run = self.out / "run1"
        run.mkdir(parents=True)
        self.assertIsNone(pipeline.last_best(run))
        rows = [dict(type="start", snapshot="0001"), dict(type="transaction", verdict="best", snapshot="0002"), dict(type="transaction", verdict="kept", snapshot="0003")]
        (run / "log.jsonl").write_text("\n".join(map(json.dumps, rows)) + '\n{"type": "transac')
        self.assertEqual(pipeline.last_best(run), run / "snapshots/0002")

    def test_another_job_or_a_strange_folder_is_refused(self):
        strange = self.dir.parent / "strange"
        strange.mkdir()
        (strange / "notes.txt").write_text("mine")
        self.edits = ["draft"]
        self.job(ANSWER, PASS).run()
        with self.assertRaisesRegex(Stop, "stay.*changed"):
            self.job(stay=["U2"]).run()
        self.write(PARTS, mark("new"))
        with self.assertRaisesRegex(Stop, "board.*changed"):
            self.job().run()
        with self.assertRaisesRegex(Stop, "holds no job"):
            Job(self.dir, strange, ["U1"]).run()
        with self.assertRaisesRegex(Stop, "folder of its own"):
            Job(self.dir, self.dir, ["U1"])

    # --- before anything is sent ---

    def test_locked_nets_cost_no_request_and_are_unlocked_only_in_the_copy(self):
        self.write(PARTS, LOCKED)
        parts = ["L1", "C1", "C2", "R1", "R2"]
        with self.assertRaisesRegex(ValueError, "locked tracks"):
            self.job(parts=parts).run()
        self.assertFalse((self.out / "calls.jsonl").exists())
        self.edits = ["draft"]
        self.job(ANSWER, PASS, parts=parts, unlock=["FB"]).run()   # the failed try has not taken the folder
        self.assertEqual([c.locked for c in Board(board_file(self.dir)).copper], [True, True])
        self.assertEqual({c.net: c.locked for c in Board(board_file(self.out / "start")).copper}, {"FB": False, "/D": True})
        self.assertIn("allowed_refs must be exactly U1, L1, C1, C2, R1, R2", self.claude.sent[0]["input"])
        self.assertRaises(ValueError, unlock, board_file(self.out / "start"), ["NO"])

    def test_private_words_paths_and_addresses_stop_every_kind_of_request(self):
        pipeline.WORDS.write_text("Acme Corp\n\n")
        for text in ("built for acme corp", "see /home/me/x", "ask a.b@example.org"):
            self.assertRaises(Private, pipeline.guard, "fine", text)
        pipeline.guard("a /Motor 1/GHA net, 10uF @ 5V")
        self.write([p.replace('"22uF"', '"ACME CORP 7"') for p in PARTS])
        with self.assertRaises(Private):
            self.job(ANSWER).run()
        self.assertEqual((self.claude.sent, (self.out / "calls.jsonl").exists()), ([], False))

    def test_dry_run_shows_the_facts_and_sends_nothing(self):
        mock.patch.stopall()   # the real conversation and harness, up to the point where a request would go out
        sent = mock.Mock(side_effect=AssertionError("sent"))
        with mock.patch.object(pipeline, "drc", drc), mock.patch.object(reviewer, "drc", drc), mock.patch.object(loop, "drc", drc), mock.patch.object(Tools, "_drc", lambda s, w: drc(w.pcb)), \
                mock.patch.object(manager.subprocess, "Popen", sent), mock.patch.object(manager.subprocess, "run", sent), mock.patch.object(loop.krt, "commit", lambda: "x"):
            files = Job(self.dir, self.out, ["U1"], say=self.said.append).dry_run()
        self.assertIn(manager.text(manager.facts(self.dir, ["U1"])), self.said)
        texts = [p for p in files if p.suffix == ".txt"]
        self.assertEqual([p.stem for p in texts], ["1-spec", "2-draft-first-message", "3-review"])
        for p in texts:
            self.assertIn("PARTS THAT STAY", p.read_text())
        self.assertGreaterEqual(sum(p.suffix == ".png" for p in files), 4)
        self.assertFalse((self.out / "calls.jsonl").exists())

    def test_the_command_says_why_it_stops(self):
        for args, why in (([str(self.dir), "--out", str(self.out)], "--ics"), ([str(self.dir), "--out", str(self.out), "--ics", "U9"], "U9")):
            with self.assertRaises(SystemExit) as e:
                main(args)
            self.assertIn(why, str(e.exception))


class ReviewTest(unittest.TestCase):
    write = test_manager.ManagerTest.write

    def setUp(self):
        test_manager.ManagerTest.setUp(self)
        self.f = manager.facts(self.dir, ["U1"])
        self.spec = manager.build(ANSWER, self.dir, self.f)
        self.start = self.dir.parent / "start"
        copy_project(self.dir, self.start)

    def faults(self, parts=PARTS, more="", start=None):
        self.write(parts, more)
        with mock.patch.object(reviewer, "drc", drc):
            return reviewer.faults(self.dir, self.spec, self.start, start or drc(board_file(self.start)))

    def test_each_fault_is_counted_from_the_start_board(self):
        self.assertEqual(reviewer.found(self.faults()), [])
        old = dict(unconnected_items=[dict(items=[dict(description=f"Pad 1 [{n}] of U1")]) for n in ("/D", "FB")], violations=[dict(type="clearance", severity="error", items=[dict(description="1")])])
        t = self.faults(more=mark("open:FB") + mark("open:/D") + mark("open:/X") + mark("bad:1") + mark("bad:2"), start=old)
        self.assertEqual([len(t[k]) for k in ("signals", "added")], [2, 1])   # FB is the block's; /X was not open; /D was, and is not ours
        thin = '(segment (start 11 10) (end {x} 10) (width 0.1) (layer "F.Cu") (net "SW"))'
        (self.start / "b.kicad_pcb").write_text((self.start / "b.kicad_pcb").read_text()[:-1] + thin.format(x=20) + ")")
        t = self.faults(more=thin.format(x=20))
        self.assertEqual((t["rules"], len(t["watch"])), ([], 1))   # no worse than the start
        self.assertEqual(len(self.faults(more=thin.format(x=30))["rules"]), 1)

    def test_capacitor_limits(self):
        for x, kind in ((8, None), (17, "watch"), (24, "far")):
            t = self.faults([re.sub(r'at 8 14', f"at {x} 10", p) if '"C1"' in p else p for p in PARTS])
            self.assertEqual([k for k in ("watch", "far") if t[k]], [kind] * bool(kind))

    def test_pours_are_left_to_stitching(self):
        t = self.faults(more=mark("open:GND") + '(zone (net "GND") (layer "F.Cu") (polygon (pts (xy 0 0) (xy 90 0) (xy 90 90))))')
        self.assertEqual((reviewer.found(t), len(t["pours"])), ([], 1))

    def test_a_verdict_must_name_the_block(self):
        ask = lambda *replies: reviewer.review(manager.Frontier(self.dir / "u.jsonl", 9, run=Claude(*map(json.dumps, replies))), self.dir, self.spec, self.f, self.faults(), drc(board_file(self.dir)), drc(board_file(self.dir)))
        self.assertEqual(ask(FIX)["verdict"], "fix")
        stranger = dict(ISSUE, parts=["U2"], nets=["/D"])
        r = ask(dict(FIX, issues=[stranger]))
        self.assertEqual((r["verdict"], r["said"]), ("pass", "fix"))
        self.assertEqual(ask(dict(FIX, issues=[stranger, dict(ISSUE, kind="x", nets=["/D"])]))["issues"], [dict(ISSUE, kind="other", nets=[])])
        self.assertEqual(ask(dict(PASS, issues=[ISSUE]))["issues"], [])
        self.assertEqual(ask(dict(PASS, verdict="maybe"), PASS)["said"], "pass")
        self.assertEqual(ask("no", "no")["verdict"], "pass")


class RulesTest(unittest.TestCase):
    write = test_manager.ManagerTest.write
    setUp = test_manager.ManagerTest.setUp

    def test_the_hole_rule_of_the_dru_reaches_the_router(self):
        dru = ('(version 1)\n# (rule "off" (constraint hole_to_hole (min 9mm)))\n(rule "a" (constraint hole_to_hole (min 0.5mm)) (condition "A.Net != B.Net"))\n'
               '(rule "b" (constraint hole_to_hole (opt 1mm) (min 10mil)))\n(rule "c" (constraint hole_clearance (min 0.8mm)))')
        self.assertEqual(hole_gap(dru), .5)
        self.assertEqual(hole_gap("(version 1)"), 0)
        self.assertRaises(ValueError, hole_gap, "(constraint hole_to_hole (min wide))")
        calls = []

        def krt(script, pcb, out, *args, **_):
            calls.append((script, args))
            shutil.copy(pcb, out)
            return 0, 0, ""
        for text, want in ((dru, True), ("(version 1)", False)):
            (self.dir / "b.kicad_dru").write_text(text)
            t = Tools(self.dir)
            with mock.patch("pcb_agent.tools.krt", krt), t._scratch() as s:
                t._run(s, "py_router/route.py", "--nets", "FB")
                t._run(s, "py_placer/place_pose.py")
            self.assertEqual("--hole-to-hole-clearance" in calls[-2][1], want)
            self.assertNotIn("--hole-to-hole-clearance", calls[-1][1])
        self.assertIsNone(Classes(board_file(self.dir)).hole_gap)

    def test_a_block_round_a_chip_that_stays_needs_no_seed(self):
        parts = ["C3"]
        f = manager.facts(self.dir, [], ["U2"], parts)
        spec = manager.build(manager.rule(f), self.dir, f, f["parts"])
        self.assertEqual((spec["scope"]["allowed_refs"], spec["decouple"]), (["C3"], {"C3": "U2"}))
        self.assertIn("small parts of U2", spec["goal"])
        with self.assertRaisesRegex(ValueError, "C9"):
            manager.facts(self.dir, [], ["U2"], ["C9"])

    def test_touching_up_keeps_the_newest_board_and_reverts_one_edit(self):
        """Longer but no worse: kept. More faults: not. Two reverts: one off the faulty board, one that takes back the edit before it."""
        empty = dict(violations=[], unconnected_items=[])
        by_edits = {0: (0, 1, 0, 0, 10), 1: (0, 1, 0, 0, 50), 2: (0, 1, 0, 0, 70), 3: (0, 0, 0, 1, 5)}
        for acts, left in ((("edit", "edit", "edit"), 2), (("edit", "edit", "edit", "revert"), 2), (("edit", "edit", "edit", "revert", "revert"), 1), (("edit", "revert", "revert"), 0)):
            todo = [x for a in acts for x in ((("edit", {}), ("submit", {})) if a == "edit" else ((a, {}),))] + [("escalate", {})]
            policy = types.SimpleNamespace(name="x", act=lambda obs: todo.pop(0))

            def edit(tools, name, args):
                tools.pcb.write_text(tools.pcb.read_text() + " ")
                tools.reload()
                return {"changed": True}
            count = lambda b: len(b.text) - len(b.text.rstrip())
            with mock.patch.object(loop, "score", lambda b, *_: by_edits[count(b)]), mock.patch.object(loop, "drc", lambda *a, **k: empty), \
                    mock.patch.object(Tools, "_drc", lambda *_: empty), mock.patch.object(Tools, "call", edit), mock.patch.object(loop.krt, "commit", lambda: "x"):
                run = self.dir.parent / f"run{len(acts)}{left}"
                loop.Harness(self.dir, run, loop.Limits(max_edits=1, max_non_improving=99), Spec(), newest=True).run(policy)
            self.assertEqual(count(Board(board_file(run / "best"))), left, acts)


if __name__ == "__main__":
    unittest.main()
