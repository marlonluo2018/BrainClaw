"""Tests for draft_state.py — the file-backed draft approval gate.

The behaviour that matters most is the asymmetry documented in the module:
check() blocks only when the draft itself says presented/reviewed, and lets the
send through (with a warning) whenever the state cannot be established.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "assistant_brain" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import draft_state  # noqa: E402

BODY = "<html><body><p>Thanks for confirming the dates.</p></body></html>\n"

# Windows temp directories are not writable under this host's sandbox (that is
# what the 34 environmental pytest failures are all about), so the tests use a
# repo-local scratch directory that .gitignore already covers, not tempfile.
SCRATCH = ROOT / ".pytest_tmp" / "draft_state"


class DraftStateTestCase(unittest.TestCase):
    def setUp(self) -> None:
        shutil.rmtree(SCRATCH, ignore_errors=True)
        SCRATCH.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, SCRATCH, ignore_errors=True)

    def write_draft(self, name: str = "draft.html", body: str = BODY) -> Path:
        path = SCRATCH / name
        path.write_text(body, encoding="utf-8")
        return path


class ReadStateTests(DraftStateTestCase):
    def test_missing_marker_reads_as_none(self) -> None:
        state, approved_at, warnings = draft_state.read_state(self.write_draft())
        self.assertIsNone(state)
        self.assertIsNone(approved_at)
        self.assertTrue(any("no draft-state marker" in w for w in warnings))

    def test_missing_file_reads_as_none_with_warning(self) -> None:
        state, _approved_at, warnings = draft_state.read_state(SCRATCH / "absent.html")
        self.assertIsNone(state)
        self.assertTrue(any("not found" in w for w in warnings))

    def test_reads_each_state(self) -> None:
        for value in ("presented", "reviewed"):
            with self.subTest(state=value):
                path = self.write_draft(f"{value}.html")
                path.write_text(f"<!-- draft-state: {value} -->\n{BODY}", encoding="utf-8")
                state, approved_at, warnings = draft_state.read_state(path)
                self.assertEqual(value, state)
                self.assertIsNone(approved_at)
                self.assertEqual([], warnings)

    def test_reads_approved_with_timestamp(self) -> None:
        path = self.write_draft()
        path.write_text(
            "<!-- draft-state: approved approved_at: 2026-11-04T13:20:00+08:00 -->\n" + BODY,
            encoding="utf-8",
        )
        state, approved_at, warnings = draft_state.read_state(path)
        self.assertEqual("approved", state)
        self.assertEqual("2026-11-04T13:20:00+08:00", approved_at)
        self.assertEqual([], warnings)

    def test_approved_without_timestamp_warns(self) -> None:
        path = self.write_draft()
        path.write_text("<!-- draft-state: approved -->\n" + BODY, encoding="utf-8")
        state, approved_at, warnings = draft_state.read_state(path)
        self.assertEqual("approved", state)
        self.assertIsNone(approved_at)
        self.assertTrue(any("approved_at" in w for w in warnings))

    def test_unrecognised_state_reads_as_none(self) -> None:
        path = self.write_draft()
        path.write_text("<!-- draft-state: sent -->\n" + BODY, encoding="utf-8")
        state, _approved_at, warnings = draft_state.read_state(path)
        self.assertIsNone(state)
        self.assertTrue(any("unrecognised" in w for w in warnings))

    def test_state_word_is_case_insensitive(self) -> None:
        path = self.write_draft()
        path.write_text("<!-- draft-state: Approved approved_at: 2026-11-04T13:20:00+08:00 -->\n" + BODY, encoding="utf-8")
        self.assertEqual("approved", draft_state.read_state(path)[0])

    def test_tolerates_irregular_spacing(self) -> None:
        path = self.write_draft()
        path.write_text("<!--draft-state:presented-->\n" + BODY, encoding="utf-8")
        self.assertEqual("presented", draft_state.read_state(path)[0])

    def test_marker_deep_in_the_body_is_ignored(self) -> None:
        """A stale marker copied into the visible body must not be picked up."""
        path = self.write_draft()
        padding = "<p>filler</p>\n" * 400
        path.write_text(padding + "<!-- draft-state: approved -->\n" + BODY, encoding="utf-8")
        self.assertIsNone(draft_state.read_state(path)[0])


class AllowSendTests(unittest.TestCase):
    def test_only_pre_approval_states_block(self) -> None:
        self.assertFalse(draft_state.should_allow_send("presented"))
        self.assertFalse(draft_state.should_allow_send("reviewed"))

    def test_approved_and_unknown_states_pass(self) -> None:
        for state in ("approved", None, "", "whatever"):
            with self.subTest(state=state):
                self.assertTrue(draft_state.should_allow_send(state))


class CheckTests(DraftStateTestCase):
    def test_check_blocks_presented_draft(self) -> None:
        path = self.write_draft()
        draft_state.mark(path, "presented")
        self.assertEqual(1, draft_state.check(path))

    def test_check_blocks_reviewed_draft(self) -> None:
        path = self.write_draft()
        draft_state.mark(path, "reviewed")
        self.assertEqual(1, draft_state.check(path))

    def test_check_allows_approved_draft(self) -> None:
        path = self.write_draft()
        draft_state.mark(path, "approved")
        self.assertEqual(0, draft_state.check(path))

    def test_check_allows_missing_file(self) -> None:
        """The send path must not be blocked by a file the gate cannot read."""
        self.assertEqual(0, draft_state.check(SCRATCH / "never-written.html"))

    def test_check_allows_draft_without_marker(self) -> None:
        self.assertEqual(0, draft_state.check(self.write_draft()))

    def test_check_allows_unrecognised_state(self) -> None:
        path = self.write_draft()
        path.write_text("<!-- draft-state: pending-approval -->\n" + BODY, encoding="utf-8")
        self.assertEqual(0, draft_state.check(path))

    def test_check_allows_empty_file(self) -> None:
        self.assertEqual(0, draft_state.check(self.write_draft(body="")))


class MarkTests(DraftStateTestCase):
    def test_mark_inserts_marker_at_top(self) -> None:
        path = self.write_draft()
        draft_state.mark(path, "presented")
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual("<!-- draft-state: presented -->", lines[0])

    def test_mark_preserves_the_draft_body(self) -> None:
        path = self.write_draft()
        draft_state.mark(path, "presented")
        self.assertTrue(path.read_text(encoding="utf-8").endswith(BODY))

    def test_mark_approved_records_given_timestamp(self) -> None:
        path = self.write_draft()
        draft_state.mark(path, "approved", "2026-11-04T13:20:00+08:00")
        self.assertEqual("approved", draft_state.read_state(path)[0])
        self.assertEqual("2026-11-04T13:20:00+08:00", draft_state.read_state(path)[1])
        self.assertIn("approved_at: 2026-11-04T13:20:00+08:00", path.read_text(encoding="utf-8"))

    def test_mark_approved_defaults_to_a_timestamp(self) -> None:
        path = self.write_draft()
        draft_state.mark(path, "approved")
        _state, approved_at, _warnings = draft_state.read_state(path)
        self.assertIsNotNone(approved_at)
        self.assertIn("approved_at:", path.read_text(encoding="utf-8"))

    def test_mark_rewrites_existing_marker_in_place(self) -> None:
        path = self.write_draft()
        draft_state.mark(path, "presented")
        draft_state.mark(path, "reviewed")
        draft_state.mark(path, "approved", "2026-11-04T13:20:00+08:00")
        text = path.read_text(encoding="utf-8")
        self.assertEqual(1, text.count("draft-state:"))
        self.assertEqual("approved", draft_state.read_state(path)[0])

    def test_mark_accepts_uppercase_state(self) -> None:
        path = self.write_draft()
        draft_state.mark(path, "Reviewed")
        self.assertEqual("reviewed", draft_state.read_state(path)[0])

    def test_mark_rejects_unknown_state(self) -> None:
        with self.assertRaises(ValueError):
            draft_state.mark(self.write_draft(), "sent")

    def test_mark_missing_file_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            draft_state.mark(SCRATCH / "absent.html", "presented")

    def test_mark_backwards_warns_that_review_is_needed_again(self) -> None:
        path = self.write_draft()
        draft_state.mark(path, "approved", "2026-11-04T13:20:00+08:00")
        _state, warnings = draft_state.mark(path, "presented")
        self.assertTrue(any("backwards" in w for w in warnings))
        self.assertEqual(1, draft_state.check(path))

    def test_mark_round_trip_is_idempotent(self) -> None:
        path = self.write_draft()
        draft_state.mark(path, "approved", "2026-11-04T13:20:00+08:00")
        first = path.read_text(encoding="utf-8")
        draft_state.mark(path, "approved", "2026-11-04T13:20:00+08:00")
        self.assertEqual(first, path.read_text(encoding="utf-8"))


class CliTests(DraftStateTestCase):
    def run_cli(self, *args: str, extra_env: dict | None = None) -> subprocess.CompletedProcess:
        env = {**__import__("os").environ}
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, str(SCRIPTS / "draft_state.py"), *args],
            cwd=ROOT,
            capture_output=True,
            env=env,
            check=False,
        )

    def test_cli_mark_then_check_approved(self) -> None:
        path = self.write_draft()
        marked = self.run_cli("mark", str(path), "approved", "--at", "2026-11-04T13:20:00+08:00")
        self.assertEqual(0, marked.returncode, marked.stderr.decode(errors="replace"))
        checked = self.run_cli("check", str(path))
        self.assertEqual(0, checked.returncode, checked.stdout.decode(errors="replace"))
        self.assertIn("ALLOW", checked.stdout.decode(errors="replace"))

    def test_cli_check_blocks_presented(self) -> None:
        path = self.write_draft()
        self.run_cli("mark", str(path), "presented")
        checked = self.run_cli("check", str(path))
        self.assertEqual(1, checked.returncode)
        self.assertIn("BLOCK", checked.stdout.decode(errors="replace"))

    def test_cli_check_allows_missing_file(self) -> None:
        checked = self.run_cli("check", str(SCRATCH / "absent.html"))
        self.assertEqual(0, checked.returncode)
        self.assertIn("WARNING", checked.stdout.decode(errors="replace"))

    def test_cli_mark_rejects_unknown_state(self) -> None:
        marked = self.run_cli("mark", str(self.write_draft()), "sent")
        self.assertNotEqual(0, marked.returncode)
        self.assertNotEqual(b"", marked.stderr)

    def test_cli_mark_missing_file_fails(self) -> None:
        self.assertEqual(2, self.run_cli("mark", str(SCRATCH / "absent.html"), "presented").returncode)

    def test_cli_requires_a_subcommand(self) -> None:
        self.assertNotEqual(0, self.run_cli().returncode)

    def test_cli_runs_with_non_utf8_parent_console(self) -> None:
        """Same requirement the other scripts meet (test_quality_gates.py:234-262)."""
        path = self.write_draft()
        failing = {"PYTHONIOENCODING": "cp1252"}
        marked = self.run_cli("mark", str(path), "approved", extra_env=failing)
        self.assertEqual(0, marked.returncode, marked.stderr.decode(errors="replace"))
        checked = self.run_cli("check", str(path), extra_env=failing)
        self.assertEqual(0, checked.returncode, checked.stderr.decode(errors="replace"))
        presented = self.write_draft("presented.html")
        self.run_cli("mark", str(presented), "presented", extra_env=failing)
        blocked = self.run_cli("check", str(presented), extra_env=failing)
        self.assertEqual(1, blocked.returncode, blocked.stderr.decode(errors="replace"))


class WorkflowContractTests(unittest.TestCase):
    """The workflow must actually call the gate, or the script changes nothing."""

    def setUp(self) -> None:
        self.workflow = (ROOT / "assistant_brain" / "workflows" / "EMAIL_WORKFLOW.md").read_text(encoding="utf-8")

    def test_workflow_calls_draft_state_check(self) -> None:
        self.assertIn("draft_state.py check", self.workflow)

    def test_workflow_calls_draft_state_mark(self) -> None:
        self.assertIn("draft_state.py mark", self.workflow)

    def test_draft_state_check_precedes_the_send_step(self) -> None:
        check_at = self.workflow.index("draft_state.py check")
        send_at = self.workflow.index("### 5. Send only after a reviewed draft is explicitly approved")
        self.assertLess(check_at, send_at)


if __name__ == "__main__":
    unittest.main()
