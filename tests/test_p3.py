import unittest, sys
from pathlib import Path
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


if __name__ == "__main__":
    unittest.main()
