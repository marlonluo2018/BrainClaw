"""The relay gate: a sync must be final before its summary reaches the user.

On 2026-11-18 the summary was relayed and two corrections followed it: the ask
reconciler re-added an ask the classifier had already written, and the surviving
line named the wrong recipient. Every fact needed to catch that was on disk; the
check ran after talking instead of before.

These tests pin the two behaviours that matter:

  * a duplicated obligation in one task is reported, and the *actual* wording
    pair from 11-18 is the fixture - not a synthetic exact copy;
  * anything the run has not finished (stale report, missing outcome, surviving
    placeholder) blocks the relay rather than producing a warning.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "assistant_brain" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import email_sync_verify  # noqa: E402
import update_task  # noqa: E402

# Windows temp directories are not reliably writable under this host sandbox,
# so tests use a repo-local scratch directory that .gitignore already covers.
SCRATCH = ROOT / ".pytest_tmp" / "email_sync_verify"

# The two lines the classifier and the reconciler each wrote for one Sandeep
# Magavi obligation. Only the referent differs, which is exactly why an
# exact-match dedupe let both through.
DUPLICATE_PAIR = (
    "- [ ] {Due: TBD} \U0001F3AF to Sandeep Magavi: Send Wendy detailed descriptions of the Alibaba, "
    "legacy app modernisation and unlocking UNBO Q1 plan rows so she can confirm they are "
    "tagged to Industry rather than AO or HCD",
    "- [ ] {Due: TBD} \U0001F3AF to Sandeep Magavi: Send Sandeep Magavi detailed descriptions of the Alibaba, "
    "legacy app modernisation and unlocking UNBO Q1 plan rows so Wendy can confirm they are "
    "tagged to Industry rather than AO or HCD",
)

TASK_TEMPLATE = """# T{fid}: Verify Fixture

**Status:** In Progress
**Created:** 2026-09-01
**Priority:** P2
**Category:** Email
**Geo:** Global
**Due:** TBD
**EPD:** —

---

## Asks

### My Actions
{my_actions}

### Waiting on Others
{waiting}

## Timeline

## Notes
- Fixture.
"""


def task_text(fid: str = "900", my_actions: str = "", waiting: str = "") -> str:
    return TASK_TEMPLATE.format(fid=fid, my_actions=my_actions, waiting=waiting)


class DuplicateAskDetectionTests(unittest.TestCase):
    """The 11-18 defect, reproduced from the wording that actually shipped."""

    def test_reports_two_open_asks_for_one_obligation(self) -> None:
        content = task_text(my_actions="\n".join(DUPLICATE_PAIR))
        duplicates = email_sync_verify.duplicate_open_asks(content)
        self.assertEqual(1, len(duplicates))
        self.assertEqual(DUPLICATE_PAIR[0], duplicates[0][0])
        self.assertEqual(DUPLICATE_PAIR[1], duplicates[0][1])

    def test_one_ask_is_not_a_duplicate(self) -> None:
        content = task_text(my_actions=DUPLICATE_PAIR[0])
        self.assertEqual([], email_sync_verify.duplicate_open_asks(content))

    def test_distinct_obligations_to_one_person_are_kept(self) -> None:
        """Same counterparty, different obligations - this must stay legal."""
        content = task_text(
            my_actions=(
                "- [ ] {Due: TBD} \U0001F3AF to Sandeep Magavi: Send the Alibaba row descriptions\n"
                "- [ ] {Due: Fri Nov 20, 2026} \U0001F3AF to Sandeep Magavi: Confirm the Q1 budget envelope"
            )
        )
        self.assertEqual([], email_sync_verify.duplicate_open_asks(content))

    def test_closed_ask_beside_its_replacement_is_not_a_duplicate(self) -> None:
        """Replacing a closed ask with a live one is the normal resolved shape."""
        content = task_text(
            my_actions=(
                "- [x] {Due: TBD} \U0001F3AF to Sandeep Magavi: Send detailed descriptions of the Alibaba rows\n"
                "- [ ] {Due: TBD} \U0001F3AF to Sandeep Magavi: Send detailed descriptions of the Alibaba rows"
            )
        )
        self.assertEqual([], email_sync_verify.duplicate_open_asks(content))

    def test_duplicates_are_detected_in_the_waiting_subsection_too(self) -> None:
        content = task_text(
            waiting=(
                "- {Due: TBD} \u23F3 Jiao Yang: Create the EPD event briefs for plan rows 1040574, "
                "1040575 and 1040576\n"
                "- {Due: TBD} \u23F3 Jiao Yang: Create the EPD event brief for plan rows 1040574, "
                "1040575 and 1040576"
            )
        )
        self.assertEqual(1, len(email_sync_verify.duplicate_open_asks(content)))


class NearDuplicateWriterTests(unittest.TestCase):
    """The writer refuses to create the defect the gate would report."""

    def test_writer_rejects_a_near_duplicate_ask(self) -> None:
        lines = [
            "## Asks",
            "",
            "### My Actions",
            DUPLICATE_PAIR[0],
            "",
            "### Waiting on Others",
            "",
        ]
        with self.assertRaises(update_task.TaskUpdateError) as caught:
            update_task._add_unique_to_subsection(
                lines, "### My Actions", DUPLICATE_PAIR[1], reject_near_duplicates=True
            )
        self.assertIn("already states this obligation", str(caught.exception))

    def test_writer_still_no_ops_on_an_exact_repeat(self) -> None:
        """Re-applying a plan must stay idempotent, not raise."""
        lines = ["## Asks", "", "### My Actions", DUPLICATE_PAIR[0], "", "### Waiting on Others", ""]
        added = update_task._add_unique_to_subsection(
            lines, "### My Actions", DUPLICATE_PAIR[0], reject_near_duplicates=True
        )
        self.assertFalse(added)
        self.assertEqual(1, sum(1 for line in lines if line.startswith("- [")))


class VerifyGateTests(unittest.TestCase):
    """The gate exit path: relay only when the run is actually finished."""

    def setUp(self) -> None:
        shutil.rmtree(SCRATCH, ignore_errors=True)
        self.tasks = SCRATCH / "tasks"
        self.tasks.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, SCRATCH, ignore_errors=True)
        self.snapshot_id = "snap1234"

    def write_json(self, name: str, payload: dict) -> Path:
        path = SCRATCH / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def build_run(
        self,
        *,
        applied_snapshot: str | None = None,
        ask_snapshot: str | None = None,
        task_body: str | None = None,
        concise: str | None = None,
        full: str | None = None,
        reviewed: bool = True,
        unresolved: bool = True,
        anchors: list[str] | None = None,
        unresolved_reason: str = "needs a decision",
    ) -> dict:
        entry = "ENTRY1"
        self.write_json(
            "latest-candidates.json",
            {
                "snapshot_id": self.snapshot_id,
                "emails": [
                    {
                        "number": 1,
                        "entry_id": entry,
                        "review_status": "review" if reviewed else "filtered",
                        "sender": "Sandeep Magavi",
                        "received_time": "2026-11-17T16:56:00+08:00",
                        "direction": "in",
                        "evidence": {"anchors": anchors or []},
                    }
                ],
            },
        )
        self.write_json(
            "latest-applied.json",
            {
                "snapshot_id": applied_snapshot or self.snapshot_id,
                "evaluated_tasks": [],
                "task_updates": [{"task": "T900", "entry_id": entry, "updated": True}],
                "ignored": [],
                "unresolved": (
                    [{"entry_id": "OTHER", "reason": unresolved_reason}] if unresolved else []
                ),
            },
        )
        self.write_json(
            "latest-ask-applied.json",
            {
                "snapshot_id": ask_snapshot or self.snapshot_id,
                "evaluated_tasks": [{"task": "T900", "updated": True}],
                "task_updates": [],
            },
        )
        self.write_json(
            "latest-mail-notes.json",
            {"snapshot_id": self.snapshot_id, "mail": {"1": "asked for rows"}},
        )
        (self.tasks / "T900-fixture.md").write_text(
            task_body if task_body is not None else task_text(my_actions=DUPLICATE_PAIR[0]),
            encoding="utf-8",
        )
        concise_path = SCRATCH / "latest-summary-concise.md"
        concise_path.write_text(
            concise
            if concise is not None
            else (
                "## \U0001F4E7 Email Sync - Tue Nov 18, 2026 \u00b7 1 emails\n\n"
                "### \U0001F4E5 Needs your decision\n\n- \u2192 #1 x\n"
            ),
            encoding="utf-8",
        )
        full_path = SCRATCH / "latest-summary-full.md"
        full_path.write_text(full if full is not None else "## Email Sync Summary\n", encoding="utf-8")
        return {
            "candidates_file": SCRATCH / "latest-candidates.json",
            "applied_file": SCRATCH / "latest-applied.json",
            "ask_applied_file": SCRATCH / "latest-ask-applied.json",
            "notes_file": SCRATCH / "latest-mail-notes.json",
            "concise_file": concise_path,
            "full_file": full_path,
            "tasks_dir": self.tasks,
        }

    def test_clean_run_is_ready(self) -> None:
        problems, _notes = email_sync_verify.verify(**self.build_run())
        self.assertEqual([], problems)

    def test_stale_applied_report_blocks_the_relay(self) -> None:
        problems, _ = email_sync_verify.verify(**self.build_run(applied_snapshot="otheropd"))
        self.assertTrue(any("stale" in problem for problem in problems), problems)

    def test_duplicate_ask_in_a_task_blocks_the_relay(self) -> None:
        problems, _ = email_sync_verify.verify(
            **self.build_run(task_body=task_text(my_actions="\n".join(DUPLICATE_PAIR)))
        )
        self.assertTrue(
            any("two open asks state the same obligation" in p for p in problems), problems
        )

    def test_surviving_placeholder_blocks_the_relay(self) -> None:
        placeholder = "{{mail #1}}"
        problems, _ = email_sync_verify.verify(
            **self.build_run(
                concise="## \U0001F4E7 Email Sync - x\n\n- `11-17 16:56` **#1** \u2192 S \u2014 " + placeholder + "\n"
            )
        )
        self.assertTrue(any("placeholder" in problem for problem in problems), problems)

    def test_unresolved_email_without_decision_block_blocks_the_relay(self) -> None:
        problems, _ = email_sync_verify.verify(
            **self.build_run(concise="## \U0001F4E7 Email Sync - x\n\n- nothing here\n")
        )
        self.assertTrue(any("Needs your decision" in problem for problem in problems), problems)

    def test_task_missing_from_the_ask_audit_blocks_the_relay(self) -> None:
        problems, _ = email_sync_verify.verify(**self.build_run(ask_snapshot="otheropd"))
        self.assertTrue(problems)

    # --- thread anchors: a structural hit is not a verdict, but leaving the
    # --- thread silently is a decision nobody can see (the 2026-11-23 miss).

    def _anchor_run(self, anchors: list[str], reason: str, task: str | None = "T900") -> dict:
        run = self.build_run(anchors=anchors)
        applied = {
            "snapshot_id": self.snapshot_id,
            "evaluated_tasks": [],
            "task_updates": ([{"task": task, "entry_id": "ENTRY1", "updated": True}] if task else []),
            "ignored": [],
            "unresolved": ([{"entry_id": "ENTRY1", "reason": reason}] if task is None else []),
        }
        run["applied_file"].write_text(json.dumps(applied), encoding="utf-8")
        return run

    def test_anchored_email_assigned_to_its_task_is_ready(self) -> None:
        problems, _ = email_sync_verify.verify(**self._anchor_run(["T900"], ""))
        self.assertEqual([], problems)

    def test_unanchored_email_needs_no_explanation(self) -> None:
        problems, _ = email_sync_verify.verify(**self._anchor_run([], "", task=None))
        self.assertEqual([], problems)

    def test_departing_from_an_anchor_without_a_placement_blocks_the_relay(self) -> None:
        """The real 2026-11-23 reason: it names T166 at length and says nothing about placement."""
        reason = (
            "Jing Cui Yang replied to the round-3 Agentic AI badge reminder: she has a "
            "permission problem. A permission case like the 44 already tracked under T166, "
            "but she was never in that list and no learner-level action is open on the task"
        )
        problems, _ = email_sync_verify.verify(**self._anchor_run(["T166"], reason, task=None))
        self.assertTrue(any("anchored to T166" in p for p in problems), problems)

    def test_departing_from_an_anchor_with_a_placement_is_ready(self) -> None:
        """A cross-topic reply inside a thread is legitimate when it says where it belongs."""
        reason = (
            "This is a T163 AIOps budget confirmation that slipped into a T166 badge "
            "thread; it belongs to T163 and is already covered there."
        )
        problems, _ = email_sync_verify.verify(**self._anchor_run(["T166"], reason, task=None))
        self.assertEqual([], problems)


if __name__ == "__main__":
    unittest.main()
