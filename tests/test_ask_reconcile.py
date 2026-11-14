"""Ask reconciliation: the second apply pass and how its result is displayed.

The property under test is not "an ask was written" but "the user can see, from
the summary alone, which asks this sync added and closed" — and that the display
is diffed from the task files on disk rather than from a plan.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from datetime import date

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "assistant_brain" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import email_sync_apply  # noqa: E402
import email_sync_summary  # noqa: E402


TASK_TEMPLATE = """# T777: Ask Reconcile Test

**Status:** In Progress
**Created:** 2026-09-01
**Priority:** P2
**Category:** Email
**Geo:** Global
**Due:** TBD
**EPD:** —
**Scope:** Fixture task for ask reconciliation.
**Exclude:** Production task data.

## Contacts
- **Requester:** Alex <alex@example.com>

## Tags
`Fixture`

---

## Asks

### My Actions

- [ ] {Due: 2026-10-10} 🎯 to Alex: Send the confirmed roster

### Waiting on Others

- {Due: 2026-10-10} ⏳ Bo: Reply with capacity

## Timeline

## Current State
- [ ] Review request

## Notes
- Test fixture.
"""

MATCHING_REVIEW = {
    "scope": "not-applicable",
    "exclude": "not-applicable",
    "tags": "not-applicable",
    "contacts": "not-applicable",
    "identifiers": "not-applicable",
}


def snapshot_email(entry_id: str = "E1") -> dict:
    return {
        "entry_id": entry_id,
        "conversation_id": "C1",
        "subject": "Fixture subject",
        "sender": "Alex <alex@example.com>",
        "to_recipients": [],
        "cc_recipients": [],
        "received_time": "2026-09-18T10:30:00+08:00",
        "folder": "Inbox",
        "body_preview": "Please review the fixture.",
    }


def ask_only_update() -> dict:
    return {
        "task": "T777",
        "source": {
            "entry_id": "E1",
            "conversation_id": "C1",
            "received_at": "2026-09-18T10:30:00+08:00",
            "direction": "in",
        },
        "timeline": None,
        "asks": {
            "add_my_actions": [{"text": "Send the observer names", "contact": "Jana", "due": "TBD"}],
            "add_waiting": [],
            "complete_my_actions": [],
            "remove_waiting": ["Reply with capacity"],
        },
        "matching_review": dict(MATCHING_REVIEW),
    }


class AskOnlyApplyTests(unittest.TestCase):
    def _fixture(self, root: Path) -> dict[str, Path]:
        tasks = root / "tasks"
        tasks.mkdir()
        task = tasks / "T777-ask-reconcile-test.md"
        task.write_text(TASK_TEMPLATE, encoding="utf-8")
        snapshot = root / "latest-input.json"
        snapshot_text = json.dumps([snapshot_email()])
        snapshot.write_text(snapshot_text, encoding="utf-8")
        snapshot_id = hashlib.sha256(snapshot_text.encode("utf-8")).hexdigest()[:16]
        metadata = root / "latest-meta.json"
        metadata.write_text(
            json.dumps({"schema_version": 1, "snapshot_id": snapshot_id, "stale": False, "stale_reason": ""}),
            encoding="utf-8",
        )
        plan = root / "latest-ask-plan.json"
        plan.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "snapshot_id": snapshot_id,
                    "evaluated_tasks": ["T777"],
                    "task_updates": [ask_only_update()],
                    "ignore": [],
                    "unresolved": [],
                }
            ),
            encoding="utf-8",
        )
        return {
            "tasks": tasks,
            "task": task,
            "snapshot": snapshot,
            "metadata": metadata,
            "plan": plan,
            "ignore": root / "ignore.json",
            "applied": root / "latest-ask-applied.json",
        }

    def _apply(self, paths: dict[str, Path]) -> dict:
        return email_sync_apply.apply_plan(
            paths["plan"],
            paths["snapshot"],
            paths["metadata"],
            paths["ignore"],
            paths["applied"],
            tasks_dir=paths["tasks"],
            asks_only=True,
        )

    def test_ask_only_plan_adds_and_closes_asks(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            report = self._apply(paths)
            content = paths["task"].read_text(encoding="utf-8")
        self.assertIn("Send the observer names", content)
        self.assertNotIn("Reply with capacity", content)
        # The timeline must not be touched by the second pass.
        self.assertNotIn("[email-in]", content)

    def test_ask_only_report_records_the_baseline_and_added_timeline(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            report = self._apply(paths)
        change = report["task_changes"]["T777"]
        self.assertEqual(len(change["asks_before"]), 2)
        self.assertEqual(change["timeline_added"], [])
        self.assertEqual(report["evaluated_tasks"][0]["task"], "T777")

    def test_ask_only_rejects_a_timeline(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            plan = json.loads(paths["plan"].read_text(encoding="utf-8"))
            plan["task_updates"][0]["timeline"] = {"tag": "email-in", "summary": "Second entry"}
            paths["plan"].write_text(json.dumps(plan), encoding="utf-8")
            original = paths["task"].read_text(encoding="utf-8")
            with self.assertRaises(email_sync_apply.SyncPlanError) as caught:
                self._apply(paths)
            self.assertIn("timeline must be null", str(caught.exception))
            self.assertEqual(original, paths["task"].read_text(encoding="utf-8"))

    def test_ask_only_rejects_field_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            plan = json.loads(paths["plan"].read_text(encoding="utf-8"))
            plan["task_updates"][0]["fields"] = {"Due": "2026-12-31"}
            paths["plan"].write_text(json.dumps(plan), encoding="utf-8")
            with self.assertRaises(email_sync_apply.SyncPlanError) as caught:
                self._apply(paths)
            self.assertIn("not allowed in an ask-only plan", str(caught.exception))

    def test_ask_only_rejects_ignore_and_unresolved(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            plan = json.loads(paths["plan"].read_text(encoding="utf-8"))
            plan["ignore"] = [{"entry_id": "E1", "reason": "noise"}]
            paths["plan"].write_text(json.dumps(plan), encoding="utf-8")
            with self.assertRaises(email_sync_apply.SyncPlanError):
                self._apply(paths)

    def test_ask_text_longer_than_the_cap_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            plan = json.loads(paths["plan"].read_text(encoding="utf-8"))
            plan["task_updates"][0]["asks"]["add_my_actions"][0]["text"] = "x" * 301
            paths["plan"].write_text(json.dumps(plan), encoding="utf-8")
            with self.assertRaises(email_sync_apply.SyncPlanError) as caught:
                self._apply(paths)
            self.assertIn("one ask is one commitment", str(caught.exception))

    def test_ask_at_the_cap_is_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            plan = json.loads(paths["plan"].read_text(encoding="utf-8"))
            plan["task_updates"][0]["asks"]["add_my_actions"][0]["text"] = "x" * email_sync_apply.ASK_TEXT_MAX
            paths["plan"].write_text(json.dumps(plan), encoding="utf-8")
            report = self._apply(paths)
        self.assertTrue(report["task_updates"][0]["updated"])

    def test_default_paths_redirect_to_the_ask_report(self) -> None:
        plan_file, applied_file = email_sync_apply._resolve_ask_only_paths(
            email_sync_apply.DEFAULT_PLAN_FILE, email_sync_apply.DEFAULT_APPLIED_FILE
        )
        self.assertEqual(plan_file, email_sync_apply.DEFAULT_ASK_PLAN_FILE)
        self.assertEqual(applied_file, email_sync_apply.DEFAULT_ASK_APPLIED_FILE)
        # An explicit, non-default path is honoured untouched.
        custom = Path("custom.json")
        self.assertEqual(
            email_sync_apply._resolve_ask_only_paths(custom, custom), (custom, custom)
        )

    def test_no_change_run_still_records_what_was_audited(self) -> None:
        """The reconciler's "nothing to change" plan is a result, not an empty run."""
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            plan = json.loads(paths["plan"].read_text(encoding="utf-8"))
            plan["task_updates"] = []
            paths["plan"].write_text(json.dumps(plan), encoding="utf-8")
            report = self._apply(paths)
        self.assertEqual(report["evaluated_tasks"][0]["task"], "T777")
        self.assertEqual(report["task_updates"], [])
        self.assertEqual(report["task_changes"], {})

    def test_cli_ask_only_writes_the_separate_report(self) -> None:
        """A bare `--asks-only` run reads/writes the ask paths, not the classifier's."""
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            paths = self._fixture(root)
            classifier_plan = root / "latest-plan.json"  # does not exist in this run
            classifier_report = root / "latest-applied.json"
            with mock.patch.object(email_sync_apply, "BRAIN_DIR", root), \
                    mock.patch.object(email_sync_apply, "DEFAULT_PLAN_FILE", classifier_plan), \
                    mock.patch.object(email_sync_apply, "DEFAULT_ASK_PLAN_FILE", paths["plan"]), \
                    mock.patch.object(email_sync_apply, "DEFAULT_APPLIED_FILE", classifier_report), \
                    mock.patch.object(email_sync_apply, "DEFAULT_ASK_APPLIED_FILE", paths["applied"]), \
                    mock.patch.object(sys, "argv", [
                        "email_sync_apply.py",
                        "--asks-only",
                        "--snapshot-file", str(paths["snapshot"]),
                        "--metadata-file", str(paths["metadata"]),
                        "--ignore-file", str(paths["ignore"]),
                    ]), mock.patch("builtins.print"):
                email_sync_apply.main()
            self.assertTrue(paths["applied"].exists())
            self.assertFalse(classifier_report.exists())


SUMMARY_CONTENT = """# T777: Fixture

**Due:** 2026-10-13

## Asks

### My Actions

- [ ] {Due: 2026-10-13} 🎯 to Alex: Send the confirmed roster
- [ ] {Due: TBD} 🎯 to Jana Pradlová: Report the observer names

### Waiting on Others

- {Due: 2026-10-10} ⏳ Jiao Yang: Confirm the class setup

## Timeline

- **2026-10-13** [email-in] Jana sent the times
"""

BASELINE_ASKS = [
    "- [ ] {Due: 2026-10-13} 🎯 to Alex: Send the confirmed roster",
    "- {Due: 2026-10-10} ⏳ Bo: Reply with capacity",
    "- {Due: 2026-10-10} ⏳ Jiao Yang: Confirm the class setup",
]


def summary_fixture(*, baseline: list[str] | None = None) -> tuple[dict, dict]:
    applied = {
        "schema_version": 1,
        "snapshot_id": "SNAP",
        "task_updates": [
            {
                "task": "T777",
                "file": "assistant_brain/tasks/T777-fixture.md",
                "entry_id": "E1",
                "updated": True,
                "changes": ["+Ask My Actions"],
            }
        ],
        "ignored": [],
        "unresolved": [],
        "evaluated_tasks": [
            {"task": "T777", "file": "assistant_brain/tasks/T777-fixture.md", "updated": True}
        ],
        "task_changes": {
            "T777": {
                "asks_before": BASELINE_ASKS if baseline is None else baseline,
                "asks_after": [],
                "timeline_added": ["- **2026-10-13** [email-in] Jana sent the times"],
            }
        },
        "audit": {},
    }
    candidates = {
        "schema_version": 1,
        "snapshot_id": "SNAP",
        "snapshot": {"fetched_at": "2026-10-14T09:00:00+08:00"},
        "task_catalog": [
            {
                "task": "T777",
                "title": "Fixture task",
                "path": "assistant_brain/tasks/T777-fixture.md",
                "geo": "China",
                "due": "2026-10-13",
            }
        ],
        "emails": [
            {
                "number": 4,
                "entry_id": "E1",
                "direction": "in",
                "received_time": "2026-10-13T19:42:00",
                "subject": "Fixture",
                "sender": "Jana Pradlová",
                "to_recipients": [],
                "cc_recipients": [],
                "review_status": "review",
                "body_preview": "",
            }
        ],
    }
    return applied, candidates


def remove_plan() -> dict:
    return {
        "task_updates": [
            {
                "task": "T777",
                "source": {"entry_id": "E1"},
                "asks": {
                    "add_my_actions": [{"text": "Report the observer names"}],
                    "remove_waiting": ["Reply with capacity"],
                },
            }
        ]
    }


class AskDisplayTests(unittest.TestCase):
    def _render(self, applied: dict, candidates: dict, *, plans=None, ask_applied=None) -> str:
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: SUMMARY_CONTENT):
            return email_sync_summary.build_concise_summary(
                applied,
                candidates,
                date(2026, 10, 14),
                plans=plans,
                ask_applied=ask_applied,
            )

    def test_added_ask_is_marked_and_closed_ask_is_listed(self) -> None:
        applied, candidates = summary_fixture()
        out = self._render(applied, candidates, plans=[remove_plan()])
        self.assertIn("🔁 Asks +1 −1", out)
        self.assertIn("➕ 🎯 Report the observer names", out)
        added_line = next(line for line in out.splitlines() if "➕ 🎯" in line)
        self.assertIn("#4", added_line)
        self.assertIn("✖ 已关闭", out)
        self.assertIn("✖ ⏳ Reply with capacity", out)

    def test_closed_ask_carries_the_email_that_closed_it(self) -> None:
        applied, candidates = summary_fixture()
        out = self._render(applied, candidates, plans=[remove_plan()])
        closed_line = next(line for line in out.splitlines() if "Reply with capacity" in line)
        self.assertIn("#4", closed_line)

    def test_no_source_email_means_no_number(self) -> None:
        applied, candidates = summary_fixture()
        out = self._render(applied, candidates, plans=[])
        closed_line = next(line for line in out.splitlines() if "Reply with capacity" in line)
        self.assertNotIn("#4", closed_line)

    def test_header_tally_counts_ask_changes(self) -> None:
        applied, candidates = summary_fixture()
        out = self._render(applied, candidates, plans=[remove_plan()])
        header = next(line for line in out.splitlines() if line.startswith("**") and "tasks updated" in line)
        self.assertIn("Asks +1 −1", header)

    def test_unchanged_task_still_states_its_verdict(self) -> None:
        applied, candidates = summary_fixture(baseline=list(BASELINE_ASKS[::2]) + [
            "- [ ] {Due: TBD} 🎯 to Jana Pradlová: Report the observer names"
        ])
        # The real report stores evaluated_tasks as objects, not bare ids.
        report = {"evaluated_tasks": [{"task": "T777", "file": "x", "updated": False, "changes": []}]}
        out = self._render(applied, candidates, ask_applied=report)
        self.assertIn("🔁 Asks 无变化 (已核 #4)", out)

    def test_missing_audit_means_no_checked_claim(self) -> None:
        applied, candidates = summary_fixture(baseline=list(BASELINE_ASKS[::2]) + [
            "- [ ] {Due: TBD} 🎯 to Jana Pradlová: Report the observer names"
        ])
        out = self._render(applied, candidates)
        self.assertIn("🔁 Asks 无变化", out)
        self.assertNotIn("已核", out)

    def test_plan_cannot_invent_a_change_that_is_not_on_disk(self) -> None:
        """The diff reads the file; a planned add that apply deduplicated is silence."""
        applied, candidates = summary_fixture(baseline=list(BASELINE_ASKS[::2]) + [
            "- [ ] {Due: TBD} 🎯 to Jana Pradlová: Report the observer names"
        ])
        ghost_plan = {
            "task_updates": [
                {
                    "task": "T777",
                    "source": {"entry_id": "E1"},
                    "asks": {"add_my_actions": [{"text": "Ghost ask that was deduplicated"}]},
                }
            ]
        }
        out = self._render(applied, candidates, plans=[ghost_plan])
        self.assertNotIn("Ghost ask", out)
        self.assertIn("🔁 Asks 无变化", out)

    def test_full_tier_lists_every_ask_change(self) -> None:
        applied, candidates = summary_fixture()
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: SUMMARY_CONTENT):
            out = email_sync_summary.build_summary(
                applied, candidates, date(2026, 10, 14), plans=[remove_plan()]
            )
        self.assertIn("### 🔁 Ask Changes This Sync", out)
        self.assertIn("+1 added, −1 closed this run.", out)
        self.assertIn("Report the observer names", out)
        self.assertIn("closed · #4", out)


class NotesSidecarTests(unittest.TestCase):
    def test_notes_fill_every_placeholder(self) -> None:
        text = (
            "- `11-10 19:42` **#4** → Jana — {{mail #4}}\n"
            "- → #8 — Bing · subject — {{create-task #8}}\n"
            "{{process observations — only if new findings; else delete this section}}\n"
        )
        notes = {
            "mail": {"4": "the only EMEA class runs Nov 26-27"},
            "create_task": {"8": "**create a Q4 task?**"},
            "process_observations": ["T777: vendor confirm step not in a process file"],
        }
        out = email_sync_summary._apply_notes(text, notes)
        self.assertNotIn("{{", out)
        self.assertIn("the only EMEA class runs Nov 26-27", out)
        self.assertIn("**create a Q4 task?**", out)
        self.assertIn("- T777: vendor confirm step not in a process file", out)

    def test_missing_note_leaves_the_placeholder_visible(self) -> None:
        """A missing one-liner must fail loudly at relay time, not render blank."""
        out = email_sync_summary._apply_notes("- **#9** — {{mail #9}}", {"mail": {}})
        self.assertIn("{{mail #9}}", out)


class AgentContractTests(unittest.TestCase):
    """The SOP, its host entrypoints and the workflow must not drift apart."""

    def test_section_helpers_ignore_horizontal_rules(self) -> None:
        content = (
            "## Asks\n\n### My Actions\n\n"
            "- [ ] {Due: TBD} 🎯 to Alex: Do it\n\n"
            "---\n\n## Timeline\n"
        )
        expected = ["- [ ] {Due: TBD} 🎯 to Alex: Do it"]
        self.assertEqual(email_sync_summary._asks_section_lines(content), expected)
        self.assertEqual(
            email_sync_apply._section_bullets(content, email_sync_apply._ASKS_SECTION), expected
        )

    def test_reconciler_sop_is_registrable_and_scoped(self) -> None:
        sop = (ROOT / "assistant_brain" / "agents" / "ask-reconciler.md").read_text(encoding="utf-8")
        self.assertTrue(sop.startswith("---\nname: ask-reconciler"))
        self.assertIn("email_sync_apply.py --asks-only", sop)
        self.assertIn("**complete `## Asks` section**", sop)
        self.assertIn("Never run `run_email_sync.py`", sop)
        self.assertIn("One ask lives on exactly one task", sop)

    def test_every_entrypoint_points_at_the_sop(self) -> None:
        for entrypoint in (".claude/agents/ask-reconciler.md",):
            text = (ROOT / entrypoint).read_text(encoding="utf-8")
            self.assertIn("name: ask-reconciler", text)
            self.assertIn("assistant_brain/agents/ask-reconciler.md", text)
            self.assertNotIn("update_task.py", text)
        config = json.loads((ROOT / "opencode.json").read_text(encoding="utf-8"))
        self.assertIn("ask-reconciler", config["agent"])
        self.assertIn("email-classifier", config["agent"])

    def test_classifier_no_longer_owns_the_summary(self) -> None:
        sop = (ROOT / "assistant_brain" / "agents" / "email-classifier.md").read_text(encoding="utf-8")
        self.assertTrue(sop.startswith("---\nname: email-classifier"))
        self.assertIn("latest-mail-notes.json", sop)
        self.assertNotIn("email_sync_summary.py", sop)
        self.assertNotIn("SUMMARY_READY", sop)

    def test_workflow_documents_both_passes(self) -> None:
        workflow = (ROOT / "assistant_brain" / "workflows" / "EMAIL_WORKFLOW.md").read_text(encoding="utf-8")
        self.assertIn("Spawn exactly one `ask-reconciler`", workflow)
        self.assertIn("--asks-only", workflow)
        self.assertIn("assistant_brain/agents/ask-reconciler.md", workflow)

    def test_format_documents_the_verdict_and_markers(self) -> None:
        fmt = (ROOT / "assistant_brain" / "formats" / "EMAIL_SYNC_FORMAT.md").read_text(encoding="utf-8")
        for marker in ("🔁 Asks", "➕ ", "✖ 已关闭", "Ask Changes This Sync"):
            self.assertIn(marker, fmt)


if __name__ == "__main__":
    unittest.main()
