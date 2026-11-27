"""Tests for reply_source.py — the thread picker built from a task's timeline.

The point of the script is to answer "which thread am I replying on?" from what the
task file already recorded, so the rules that matter are: order by the real date
(the file is not strictly newest-first), group only by recorded ConversationID,
and never claim a source that the timeline does not support.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "assistant_brain" / "scripts"))

import reply_source  # noqa: E402

TASK = """# T999: Fixture

## Timeline
- **Wed Nov 25, 2026** [email-in] Newest inbound on conv-A <!-- email:AAAAIN3 --> <!-- conversation:conv-A -->
- **Tue Nov 24, 2026 12:46** [email-out] My reply on conv-A <!-- email:AAAAOUT1 -->
- **Tue Nov 24, 2026 12:52** [email-in] His reply on conv-A <!-- email:AAAAIN2 --> <!-- conversation:conv-A -->
- **Mon Nov 23, 2026** [email-in] Older inbound on conv-A <!-- email:AAAAIN1 --> <!-- conversation:conv-A -->
- **Fri Nov 06, 2026** [email-in] Mandy on conv-B <!-- email:BBBBIN1 --> <!-- conversation:conv-B -->
- **Thu Oct 08, 2026** [email-in] Old mail with no conversation marker <!-- email:CCCCIN1 -->
"""


class ReplySourceTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "T999-fixture.md"
        self.path.write_text(TASK, encoding="utf-8")

    def tearDown(self):
        self.dir.cleanup()

    def test_groups_by_conversation_and_orders_by_real_date(self):
        payload = reply_source.collect(self.path)
        self.assertEqual(len(payload["threads"]), 2)
        conv_a = payload["threads"][0]
        self.assertEqual(conv_a["conversation_id"], "conv-A")
        # entries without a marker must not be forced into a thread — the fixture's
        # 12:46 outbound carries none, exactly like the entry that hid the 11/25 case
        self.assertEqual(conv_a["messages"], 3)
        self.assertEqual(len(payload["unattributed"]), 2)

    def test_newest_message_wins_over_file_order(self):
        """The 11/24 12:52 entry sits after the 12:46 one in the file, and the
        11/25 one sits at the top — the newest is the 11/25 inbound either way."""
        payload = reply_source.collect(self.path)
        conv_a = payload["threads"][0]
        self.assertEqual(conv_a["newest_message"]["entry_id"], "AAAAIN3")
        self.assertTrue(conv_a["last_message_is_inbound"])
        self.assertEqual(conv_a["recommended_source"], "AAAAIN3")

    def test_unanswered_thread_reports_last_inbound(self):
        payload = reply_source.collect(self.path)
        conv_b = payload["threads"][1]
        self.assertEqual(conv_b["last_inbound"]["entry_id"], "BBBBIN1")
        self.assertIsNone(conv_b["last_outbound"])

    def test_render_asks_for_a_choice_only_with_several_threads(self):
        text = reply_source.render(reply_source.collect(self.path))
        self.assertIn("确认用哪一条", text)
        single = dict(reply_source.collect(self.path))
        single["threads"] = single["threads"][:1]
        self.assertNotIn("确认用哪一条", reply_source.render(single))

    def test_render_points_at_the_live_thread_check(self):
        text = reply_source.render(reply_source.collect(self.path))
        self.assertIn("reply/redirect", text)


if __name__ == "__main__":
    unittest.main()
