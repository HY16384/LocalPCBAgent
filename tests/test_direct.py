"""Arm A: the open conversation, its caps, and the turns of the policy, with stand-ins for `claude`, KiCad and the router."""
import contextlib
import fcntl
import io
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from pcb_agent import direct, manager
from pcb_agent.manager import CapReached, Frontier, Talk
from pcb_agent.tools import _drawings_back
from tests.test_manager import PARTS

sys.path.append(str(Path(__file__).resolve().parent.parent / "scripts"))
import p2_arms   # noqa: E402


class Process:
    """An open `claude -p`: one result per message, with the price of the conversation so far."""
    def __init__(self, *replies, tools=()):
        self.replies, self.heard, self.tools, self.usd = list(replies), [], list(tools), 0

    def __call__(self, cmd, **k):
        self.cmd, self.stdin, self.stdout = cmd, self, self
        return self

    def write(self, line):
        self.heard.append(json.loads(line)["message"]["content"])

    def __iter__(self):
        self.usd += .25
        text = self.replies.pop(0)
        for r in ([] if text is None else [dict(type="system", subtype="init", tools=self.tools, mcp_servers=[]), dict(type="assistant", message=dict(model=manager.MODEL)),
                                           dict(type="result", is_error=False, result=text, usage={}, total_cost_usd=self.usd, duration_ms=1)]):
            yield json.dumps(r) + "\n"

    flush = close = kill = wait = lambda self, *_: None


def act(name, **args):
    return json.dumps(dict(why="", action=name, args=args))


class DirectTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        (self.dir / "b.kicad_pcb").write_text('(kicad_pcb (layers (0 "F.Cu" signal) (2 "B.Cu" signal)) ' + "\n".join(PARTS) + ")")

    def policy(self, *replies, turns=30, calls=99, usd=99, **k):
        self.claude = Process(*replies, **k)
        self.front = Frontier(self.dir / "u.jsonl", calls, max_usd=usd)
        talk = Talk(self.front, "brief", popen=self.claude, task="t")
        self.addCleanup(talk.close)
        return direct.Direct(talk, turns)

    def obs(self, results=(), history=()):
        row = dict(net="FB", open=True, length_mm=1, vias=0, ideal_mm=1, excess_mm=0, in_the_way=[], blocking_nets=[], blocking_parts=[])
        return dict(pcb=str(self.dir / "b.kicad_pcb"), goal="g", bbox=[0, 0, 50, 50], history=list(history), focus=[dict(net="FB", pads=[], vias_at=[], track_mm_by_layer={})], layers=["F.Cu"], score=(0, 1, 0, 0, 9),
                    best=(0, 1, 0, 0, 9), problems=[], constraint_violations=[], suspects=[row], crossings=[], parts=[], nets=["FB"], movable=["U1", "R1"], edits_left=6, results=list(results))

    def ledger(self, kind):
        return [r for l in (self.dir / "u.jsonl").read_text().splitlines() if (r := json.loads(l))["type"] == kind]

    def test_turns(self):
        """Edit, score, revert, done: every message holds only what is new, with both views after each score."""
        p = self.policy(act("reroute_nets", nets=["FB"]), act("revert"), "Sorry, no.", act("done"))
        self.assertEqual(p.act(self.obs()), ("reroute_nets", dict(nets=["FB"])))
        edit = dict(tool="reroute_nets", args=dict(nets=["FB"]), ok=True, changed=True)
        self.assertEqual(p.act(self.obs([edit])), ("submit", {}))   # scored without another request
        kept = dict(edits=[edit], verdict="kept", score=(0, 2, 0, 0, 9))
        self.assertEqual(p.act(self.obs(history=[kept])), ("revert", {}))
        self.assertEqual(p.act(self.obs(history=[kept, dict(edits=[], verdict="reverted_to_best", score=None)])), ("escalate", dict(reason="done")))
        kinds = [[b["type"] for b in m] for m in self.claude.heard]
        self.assertEqual([k.count("image") for k in kinds], [2, 2, 2, 0])   # the last one only says that the answer was no use
        self.assertIn('"transaction": "kept"', self.claude.heard[1][0]["text"])
        self.assertIn("not a usable tool call", self.claude.heard[3][0]["text"])
        self.assertIn("Requests left after this one: 26.", self.claude.heard[3][-1]["text"])
        self.assertEqual(self.claude.cmd[self.claude.cmd.index("--tools") + 1], "")
        self.assertEqual([r["list_price_usd"] for r in self.ledger("reply")], [.25] * 4)   # each call's own share
        self.assertEqual({r["task"] for r in self.ledger("call")}, {"t"})

    def test_every_end_keeps_the_best_board(self):
        for why, k in (("2 requests are used", dict(turns=2)), ("2 of 2 calls", dict(calls=2)), ("0.50 of 0.5 USD", dict(usd=.5))):
            (self.dir / "u.jsonl").unlink(missing_ok=True)
            p = self.policy(act("revert"), act("revert"), act("revert"), **k)
            got = [p.act(self.obs(history=[dict(edits=[], verdict="reverted_to_best", score=None)] * n)) for n in range(3)]
            self.assertEqual([g[0] for g in got], ["revert", "revert", "escalate"])
            self.assertIn(why, got[2][1]["reason"])
            self.assertEqual(len(self.ledger("call")), 2)
        for why, p in (("claude -p failed", self.policy(None)), ("had tools", self.policy(act("done"), tools=["Bash"]))):
            name, args = p.act(self.obs())
            self.assertEqual(name, "escalate")
            self.assertIn(why, args["reason"])

    def test_the_ledger_is_never_read_half_written(self):
        """Arms side by side share it: a reply waits while another process counts the calls."""
        front = Frontier(self.dir / "u.jsonl", 9)
        front._begin()
        with open(self.dir / "u.jsonl") as other:
            fcntl.flock(other, fcntl.LOCK_EX)
            t = threading.Thread(target=front._log, kwargs=dict(type="reply", n=1))
            t.start()
            t.join(.2)
            self.assertTrue(t.is_alive())
            self.assertEqual(len(self.ledger("reply")), 0)
        t.join(5)
        self.assertEqual(len(self.ledger("reply")), 1)

    def test_the_smoke_test_stops_a_wrong_price(self):
        """Turns that cost what their tokens cost pass; a price that is not the turn's own, or a cache that is not read, does not."""
        def row(n, new, read, usd=None):
            r = dict(n=n, error=False, session_usd=1, usage=dict(input_tokens=2, cache_creation_input_tokens=new, cache_read_input_tokens=read, output_tokens=300))
            return dict(r, list_price_usd=p2_arms.tokens(r)[1] if usd is None else usd)
        good = [row(1, 9000, 0), row(2, 4000, 9000), row(3, 4000, 13000)]
        with contextlib.redirect_stdout(io.StringIO()):
            p2_arms.gate(good, 3)
            for bad in ([*good[:2], row(3, 4000, 13000, -.01)], [*good[:2], row(3, 17000, 0)], good[:2], [*good[:2], dict(good[2], error=True)], [row(1, 90000, 0), row(2, 40000, 90000), row(3, 40000, 130000)]):
                with self.assertRaises(SystemExit):
                    p2_arms.gate(bad, 3)

    def test_the_brief_offers_no_search(self):
        text = direct.brief(dict(seeds=["U1"], ground="GND", min_track_mm=.1, default_track_mm=.2, movable={}, fixed={}, nets={}, pairs=[]), dict(a=1))
        self.assertNotIn("place_layout", text)
        self.assertIn('{"why": "one short sentence", "action"', text)
        self.assertEqual([n for n in direct.ACTIONS if n not in text], [])

    def test_lettering_goes_back_to_copper(self):
        """KRT moves the board's texts and graphics off copper. Two equal ones that differ only in place both return, and its new tracks stay."""
        text = lambda layer, x: f'(gr_text "13V (max" (at {x} 1) (layer "{layer}" knockout) (uuid "{x}"))'
        before = f'(kicad_pcb {text("F.Cu", 1)} {text("B.Cu", 2)} (gr_line (layer "Edge.Cuts") (uuid "3")))'
        after = f'(kicad_pcb {text("F.SilkS", 1)} {text("B.SilkS", 2)} (gr_line (layer "Edge.Cuts") (uuid "3")) (segment (layer "F.Cu")))'
        self.assertEqual(_drawings_back(before, after), before[:-1] + ' (segment (layer "F.Cu")))')

    def test_a_late_gain_must_be_material(self):
        """2% of the block's own cost, not of the whole board's: the 900 mm elsewhere say nothing about an arm."""
        log = lambda *ends: [dict(type="start", score=[0, 1, 0, 0, 1000])] + [r for best in ends for r in (dict(type="edit", tool="place_at", args={}, requests=1), dict(type="transaction", best=best))]
        early = [[0, 0, 0, 0, 1000]] * 3
        for last, gain in (([0, 0, 0, 0, 999], False), ([0, 0, 0, 0, 990], True)):
            self.assertEqual(p2_arms.late_gain(log(*early, *[last] * p2_arms.STILL), 900)[0], gain)
        done, capped = (dict(type="control", tool="escalate", args=dict(reason=why)) for why in ("done", "30 requests are used"))
        gained = log(*early, [0, 0, 0, 0, 990])
        self.assertEqual([p2_arms.late_gain([*gained, end], 900)[0] for end in (done, capped)], [False, True])   # it ended itself: nothing stopped it early
        self.assertTrue(p2_arms.better([0, 0, 0, 0, 1000], [0, 1, 0, 0, 950], 900))
        self.assertFalse(p2_arms.better([0, 0, 0, 0, 999], [0, 0, 0, 0, 1000], 900))


if __name__ == "__main__":
    unittest.main()
