"""Tests for the --authority gate on update_task.py.

The three levels are the checkable boundary for "autonomous writing":

  observe       plans nothing, writes nothing, reports the would-write diff
  needs_review  writes Timeline / Asks / Tags / Due / EPD only, defers the rest
  autonomous    writes everything (the default, i.e. unchanged behaviour)

Windows temp directories are not writable under this host's sandbox (that is
what the environmental pytest failures are about), so these tests use a
repo-local scratch directory instead of tempfile.
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "assistant_brain" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import update_task  # noqa: E402

SCRATCH = ROOT / ".pytest_tmp" / "task_authority"

TASK_TEMPLATE = """# T001: Authority Test

**Status:** In Progress
**Created:** 2026-09-01
**Priority:** P2
**Category:** Email
**Geo:** Global
**Due:** TBD
**EPD:** —
**Scope:** Fixture review communications and approvals.
**Exclude:** Production task data.

---

## Contacts
- **Requester:** Alex <alex@example.com>

## Stakeholders

### RACI Matrix

| Stakeholder | Role |
|-------------|------|
| Alex <alex@example.com> | A |

**Legend:** R=Responsible, A=Accountable, C=Consulted, I=Informed

## Tags
`Fixture`, `Review`

---

## Asks

### My Actions

### Waiting on Others

## Timeline

## Current State
- [ ] Review request

## Notes
- Test fixture.
"""


def reviewed_states() -> dict:
    return {
        "scope": "checked-no-change",
        "exclude": "checked-no-change",
        "tags": "checked-no-change",
        "contacts": "checked-no-change",
        "identifiers": "checked-no-change",
    }


def base_update() -> dict:
    """An update that only touches what needs_review allows."""
    return {
        "task": "T001",
        "source": {
            "entry_id": "E1",
            "conversation_id": "C1",
            "received_at": "2026-09-18T10:30:00+08:00",
            "direction": "in",
        },
        "timeline": {"tag": "email-in", "summary": "Alex requested fixture review."},
        "asks": {
            "add_my_actions": [{"due": "TBD", "contact": "Alex", "text": "Review fixture"}],
            "add_waiting": [],
            "complete_my_actions": [],
            "remove_waiting": [],
        },
        "current_state": {"add": [], "complete": []},
        "fields": {},
        "tags": {"add": [], "remove": []},
        "matching_review": reviewed_states(),
    }


def beyond_review_update() -> dict:
    """An update whose every change needs_review must refuse."""
    update = base_update()
    update["timeline"] = None
    update["asks"] = {}
    update["fields"] = {
        "Status": "🔴 Blocked",
        "Priority": "P1",
        "Scope": "Fixture review communications and approvals for Q4.",
        "Exclude": "Production task data and internal budgets.",
    }
    update["contacts"] = {
        "upsert": [{"name": "Casey", "email": "casey@example.com", "role": "Approver"}],
        "remove": [],
    }
    update["raci"] = {
        "upsert": [{"name": "Casey", "email": "casey@example.com", "role": "C"}],
        "remove": [],
    }
    update["notes"] = {"add": ["Metadata refreshed."]}
    review = reviewed_states()
    review["scope"] = "updated"
    review["exclude"] = "updated"
    review["contacts"] = "updated"
    update["matching_review"] = review
    return update


def mixed_update() -> dict:
    """One allowed timeline row on top of changes that must be deferred."""
    update = beyond_review_update()
    update["timeline"] = {"tag": "email-in", "summary": "Alex requested fixture review."}
    return update


def apply_with_retry(task: Path, update: dict, authority: str = update_task.DEFAULT_AUTHORITY) -> dict:
    """apply_structured_task_update, retried around a host-sandbox quirk.

    This host's file sandbox intermittently denies an os.replace() that
    overwrites an existing file (measured ~3 in 40 attempts inside the
    workspace), which is the same class of environmental PermissionError as the
    tempfile-directory failures elsewhere in this suite. Retrying keeps the
    assertions meaningful instead of turning them into flaky no-ops.
    """
    last: Exception | None = None
    for _attempt in range(6):
        try:
            return update_task.apply_structured_task_update(task, update, authority)
        except PermissionError as exc:  # pragma: no cover - environmental
            last = exc
    raise AssertionError(f"apply kept failing under the host sandbox: {last}")


class AuthorityTestCase(unittest.TestCase):
    def setUp(self) -> None:
        shutil.rmtree(SCRATCH, ignore_errors=True)
        SCRATCH.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, SCRATCH, ignore_errors=True)

    def task_file(self, name: str = "T001-authority-test.md", content: str = TASK_TEMPLATE) -> Path:
        path = SCRATCH / name
        path.write_text(content, encoding="utf-8")
        return path


class ClassificationTests(unittest.TestCase):
    """The gate classifies the plan's existing change phrases; it never invents them."""

    def test_every_change_phrase_from_plan_task_update_is_classified(self) -> None:
        for update in (base_update(), beyond_review_update(), mixed_update()):
            _planned, report = update_task.plan_task_update(TASK_TEMPLATE, update, "autonomous")
            categories = {update_task.change_category(change) for change in report["changes"]}
            self.assertTrue(categories)
            self.assertEqual([], [c for c in categories if c.startswith("unclassified:")])

    def test_categories_match_the_documented_boundary(self) -> None:
        self.assertEqual("timeline", update_task.change_category("+Timeline Mon Oct 12, 2026 [email-in]"))
        self.assertEqual("ask-add", update_task.change_category("+Ask My Actions"))
        self.assertEqual("ask-close", update_task.change_category("✅ Ask completed: Review fixture"))
        self.assertEqual("ask-close", update_task.change_category("-Waiting resolved: Casey"))
        self.assertEqual("tags", update_task.change_category("Tags"))
        self.assertEqual("contacts", update_task.change_category("Contacts"))
        self.assertEqual("raci", update_task.change_category("RACI"))
        self.assertEqual("notes", update_task.change_category("Notes"))
        self.assertEqual("field:Due", update_task.change_category("Field Due"))
        self.assertEqual("field:EPD", update_task.change_category("Field EPD"))
        self.assertEqual("field:Scope", update_task.change_category("Field Scope"))

    def test_unknown_phrases_fail_closed(self) -> None:
        self.assertTrue(update_task.change_category("Something new").startswith("unclassified:"))
        decision = update_task.assert_authority(["Something new"], "needs_review")
        self.assertEqual([], decision.allowed)
        self.assertEqual(["Something new"], decision.deferred)


class ObserveTests(AuthorityTestCase):
    def test_observe_never_writes_and_reports_the_would_write_diff(self) -> None:
        task = self.task_file()
        before = task.read_text(encoding="utf-8")
        result = apply_with_retry(task, beyond_review_update(), "observe")
        self.assertEqual(before, task.read_text(encoding="utf-8"))
        self.assertFalse(result["updated"])
        self.assertTrue(result["would_write"])
        self.assertIn("+**Scope:** Fixture review communications and approvals for Q4.", result["diff"])
        self.assertIn("-**Scope:** Fixture review communications and approvals.", result["diff"])
        self.assertTrue(result["would_write_changes"])

    def test_observe_allows_every_change_because_it_writes_nothing(self) -> None:
        _planned, report = update_task.plan_task_update(TASK_TEMPLATE, beyond_review_update(), "observe")
        self.assertNotIn("deferred", report)
        self.assertFalse(report["updated"])
        self.assertTrue(report["would_write"])

    def test_observe_cli_exits_zero_and_leaves_the_file_untouched(self) -> None:
        task = self.task_file()
        before = task.read_text(encoding="utf-8")
        stdout = io.StringIO()
        argv = [
            "update_task.py",
            "--task", "T001-authority-test",
            "--entry-id", "E1",
            "--received-at", "2026-09-18T10:30:00+08:00",
            "--direction", "in",
            "--timeline", "Alex requested fixture review.",
            "--tag", "email-in",
            "--authority", "observe",
        ]
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(update_task, "find_task_file", return_value=task), \
                contextlib.redirect_stdout(stdout):
            update_task.main()
        self.assertEqual(before, task.read_text(encoding="utf-8"))
        payload = json.loads(stdout.getvalue().splitlines()[0])
        self.assertFalse(payload["updated"])
        self.assertTrue(payload["would_write"])
        self.assertIn("--- a/task", stdout.getvalue())


class NeedsReviewTests(AuthorityTestCase):
    def test_allowed_changes_are_written(self) -> None:
        task = self.task_file()
        result = apply_with_retry(task, base_update(), "needs_review")
        content = task.read_text(encoding="utf-8")
        self.assertTrue(result["updated"])
        self.assertNotIn("deferred", result)
        self.assertIn("[email-in] Alex requested fixture review.", content)
        self.assertIn("🎯 to Alex: Review fixture", content)

    def test_tags_and_due_and_epd_are_allowed(self) -> None:
        update = base_update()
        update["timeline"] = None
        update["asks"] = {}
        update["fields"] = {"Due": "2026-10-31", "EPD": "1037118"}
        update["tags"] = {"add": ["Q4"], "remove": []}
        review = reviewed_states()
        review["tags"] = "updated"
        review["identifiers"] = "updated"
        update["matching_review"] = review
        task = self.task_file()
        result = apply_with_retry(task, update, "needs_review")
        content = task.read_text(encoding="utf-8")
        self.assertTrue(result["updated"])
        self.assertNotIn("deferred", result)
        self.assertIn("**Due:** 2026-10-31", content)
        self.assertIn("**EPD:** 1037118", content)
        self.assertIn("`Q4`", content)

    def test_out_of_scope_changes_are_deferred_and_not_written(self) -> None:
        task = self.task_file()
        before = task.read_text(encoding="utf-8")
        result = apply_with_retry(task, mixed_update(), "needs_review")
        content = task.read_text(encoding="utf-8")

        self.assertTrue(result["updated"], "the allowed timeline row must still be written")
        self.assertIn("[email-in] Alex requested fixture review.", content)
        self.assertNotEqual(before, content)

        expected = ["Field Status", "Field Priority", "Field Scope", "Field Exclude",
                    "Contacts", "RACI", "Notes"]
        self.assertEqual(sorted(expected), sorted(result["deferred"]))
        for phrase in expected:
            self.assertNotIn(phrase, result["changes"], phrase)

        # Nothing out of scope reached the file.
        self.assertIn("**Scope:** Fixture review communications and approvals.", content)
        self.assertIn("**Status:** In Progress", content)
        self.assertIn("**Priority:** P2", content)
        self.assertNotIn("casey@example.com", content)
        self.assertNotIn("Metadata refreshed.", content)

    def test_fully_deferred_update_writes_nothing(self) -> None:
        task = self.task_file()
        before = task.read_text(encoding="utf-8")
        result = apply_with_retry(task, beyond_review_update(), "needs_review")
        self.assertEqual(before, task.read_text(encoding="utf-8"))
        self.assertFalse(result["updated"])
        self.assertEqual([], result["changes"])
        self.assertEqual(7, len(result["deferred"]))

    def test_deferred_plan_still_passes_validation(self) -> None:
        # matching_review says "updated" for scope/exclude/contacts; after
        # pruning, those states must be downgraded or validation would reject
        # the plan outright instead of deferring it.
        _planned, report = update_task.plan_task_update(TASK_TEMPLATE, beyond_review_update(), "needs_review")
        self.assertFalse(report["updated"])
        self.assertTrue(report["deferred"])


class AutonomousTests(AuthorityTestCase):
    def test_default_authority_is_autonomous(self) -> None:
        self.assertEqual("autonomous", update_task.DEFAULT_AUTHORITY)

    def test_default_behaviour_is_unchanged(self) -> None:
        """Default must produce byte-identical output to an explicit autonomous run."""
        for update in (base_update(), beyond_review_update(), mixed_update()):
            default_plan = update_task.plan_task_update(TASK_TEMPLATE, update)
            explicit_plan = update_task.plan_task_update(TASK_TEMPLATE, update, "autonomous")
            self.assertEqual(default_plan[0], explicit_plan[0])
            self.assertEqual(default_plan[1], explicit_plan[1])
            self.assertNotIn("deferred", default_plan[1])
            self.assertNotIn("authority", default_plan[1])
            self.assertNotIn("diff", default_plan[1])

    def test_default_report_has_exactly_the_previous_keys(self) -> None:
        # Guard against accidental plan-format changes on the default path.
        _planned, report = update_task.plan_task_update(TASK_TEMPLATE, mixed_update())
        self.assertEqual({"updated", "changes"}, set(report))

    def test_autonomous_writes_every_change(self) -> None:
        task = self.task_file()
        result = apply_with_retry(task, beyond_review_update(), "autonomous")
        content = task.read_text(encoding="utf-8")
        self.assertTrue(result["updated"])
        self.assertNotIn("deferred", result)
        self.assertIn("**Status:** 🔴 Blocked", content)
        self.assertIn("**Priority:** P1", content)
        self.assertIn("**Scope:** Fixture review communications and approvals for Q4.", content)
        self.assertIn("Casey <casey@example.com>", content)
        self.assertIn("- Metadata refreshed.", content)

    def test_apply_default_matches_explicit_autonomous_on_disk(self) -> None:
        default_task = self.task_file("T001-default.md")
        explicit_task = self.task_file("T001-explicit.md")
        apply_with_retry(default_task, mixed_update())
        apply_with_retry(explicit_task, mixed_update(), "autonomous")
        self.assertEqual(
            default_task.read_text(encoding="utf-8"),
            explicit_task.read_text(encoding="utf-8"),
        )


class AuthorityValidationTests(AuthorityTestCase):
    def test_unknown_authority_is_rejected(self) -> None:
        with self.assertRaises(update_task.TaskAuthorityError):
            update_task.assert_authority(["Tags"], "sometimes")
        with self.assertRaises(update_task.TaskAuthorityError):
            update_task.plan_task_update(TASK_TEMPLATE, base_update(), "sometimes")

    def test_cli_rejects_unknown_authority(self) -> None:
        completed = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS / "update_task.py"),
                "--task", "T001",
                "--entry-id", "E1",
                "--received-at", "2026-09-18T10:30:00+08:00",
                "--direction", "in",
                "--authority", "sometimes",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(2, completed.returncode)


class CallSignatureCompatibilityTests(AuthorityTestCase):
    """The gate must not force existing callers to change how they call us."""

    def test_two_argument_plan_task_update_still_works(self) -> None:
        planned, report = update_task.plan_task_update(TASK_TEMPLATE, base_update())
        self.assertTrue(report["updated"])
        self.assertIn("[email-in]", planned)
        self.assertEqual({"updated", "changes"}, set(report))

    def test_email_sync_call_site_survives_a_two_argument_mock(self) -> None:
        """email_sync_apply used to call plan_task_update(content, update), and the
        existing concurrent-writer test replaces it with a two-argument fake."""
        import email_sync_apply

        calls: list[str] = []

        def fake(content: str, update: dict):
            calls.append(update["task"])
            return update_task.plan_task_update(content, update)

        with mock.patch.object(email_sync_apply, "plan_task_update", side_effect=fake):
            planned, changes = email_sync_apply.plan_task_update(TASK_TEMPLATE, base_update())
        self.assertEqual(["T001"], calls)
        self.assertTrue(planned)
        self.assertIn("+Timeline Fri Sep 18, 2026 [email-in]", changes["changes"])

    def test_email_sync_calls_the_planner_with_two_arguments(self) -> None:
        """A three-argument call here would break the documented call contract."""
        import inspect
        import email_sync_apply
        source = inspect.getsource(email_sync_apply.build_application)
        self.assertIn("plan_task_update(original, update)", source)
        self.assertIn("restrict_to_authority(", source)


class EmailSyncAuthorityTests(AuthorityTestCase):
    """email sync: autonomous by default, needs_review only when told to be.

    TASK_WORKFLOW.md step 3a requires the email sync to maintain
    Contacts/RACI/Scope/Exclude/Tags, so tightening the default would retire a
    documented workflow. needs_review is an explicit operator choice.
    """

    def _sync_fixture(self, name: str) -> dict:
        import hashlib

        root = SCRATCH / name
        root.mkdir(parents=True, exist_ok=True)
        tasks = root / "tasks"
        tasks.mkdir(exist_ok=True)
        task = tasks / "T001-authority-test.md"
        task.write_text(TASK_TEMPLATE, encoding="utf-8")

        snapshot_item = {
            "entry_id": "E1",
            "conversation_id": "C1",
            "subject": "Fixture subject",
            "sender": "Alex <alex@example.com>",
            "to_recipients": [],
            "cc_recipients": [],
            "received_time": "2026-09-18T10:30:00+08:00",
            "folder": "Inbox",
            "body_preview": "Please review the fixture.",
        }
        snapshot_file = root / "latest-input.json"
        snapshot_text = json.dumps([snapshot_item])
        snapshot_file.write_text(snapshot_text, encoding="utf-8")
        snapshot_id = hashlib.sha256(snapshot_text.encode("utf-8")).hexdigest()[:16]

        metadata_file = root / "latest-meta.json"
        metadata_file.write_text(json.dumps({
            "schema_version": 1,
            "snapshot_id": snapshot_id,
            "stale": False,
            "stale_reason": "",
        }), encoding="utf-8")

        update = base_update()
        update["contacts"] = {
            "upsert": [{"name": "Casey", "email": "casey@example.com", "role": "Approver"}],
            "remove": [],
        }
        review = reviewed_states()
        review["contacts"] = "updated"
        update["matching_review"] = review

        plan_file = root / "latest-plan.json"
        plan_file.write_text(json.dumps({
            "schema_version": 1,
            "snapshot_id": snapshot_id,
            "evaluated_tasks": ["T001"],
            "task_updates": [update],
            "ignore": [],
            "unresolved": [],
        }), encoding="utf-8")

        return {
            "root": root,
            "tasks": tasks,
            "task": task,
            "plan": plan_file,
            "snapshot": snapshot_file,
            "metadata": metadata_file,
            "ignore": root / "ignore.json",
            "applied": root / "latest-applied.json",
        }

    def test_default_authority_is_autonomous(self) -> None:
        import email_sync_apply
        self.assertEqual("autonomous", email_sync_apply.DEFAULT_EMAIL_SYNC_AUTHORITY)

    def test_resolve_authority_defaults_to_autonomous(self) -> None:
        import email_sync_apply
        for environ in ({}, {"ASSISTANT_AUTHORITY": ""}, {"ASSISTANT_AUTHORITY": "   "}):
            with self.subTest(environ=environ):
                self.assertEqual("autonomous", email_sync_apply.resolve_authority(environ))

    def test_resolve_authority_honours_the_override(self) -> None:
        import email_sync_apply
        for value in ("observe", "needs_review", "autonomous"):
            with self.subTest(value=value):
                self.assertEqual(
                    value,
                    email_sync_apply.resolve_authority({"ASSISTANT_AUTHORITY": value}),
                )

    def test_resolve_authority_rejects_a_nonsense_value(self) -> None:
        import email_sync_apply
        with self.assertRaises(update_task.TaskAuthorityError):
            email_sync_apply.resolve_authority({"ASSISTANT_AUTHORITY": "sometimes"})

    def test_autonomous_default_writes_contacts(self) -> None:
        """Behaviour at the default must equal HEAD: Contacts/Scope still written."""
        import email_sync_apply
        paths = self._sync_fixture("sync-autonomous")
        with mock.patch.object(email_sync_apply, "EMAIL_SYNC_AUTHORITY", "autonomous"):
            report = email_sync_apply.apply_plan(
                paths["plan"], paths["snapshot"], paths["metadata"],
                paths["ignore"], paths["applied"], tasks_dir=paths["tasks"],
            )
        content = paths["task"].read_text(encoding="utf-8")
        self.assertIn("Casey <casey@example.com>", content)
        self.assertIn("[email-in] Alex requested fixture review.", content)
        self.assertEqual("autonomous", report["authority"])
        self.assertEqual(0, report["audit"]["deferred_count"])
        self.assertEqual([], report["audit"]["deferred_summary"])
        # The key is absent when nothing was deferred, exactly as before the gate.
        self.assertNotIn("deferred", report["task_updates"][0])

    def test_needs_review_defers_contacts_and_reports_them(self) -> None:
        """When an operator tightens the level, the deferral must be readable."""
        import email_sync_apply
        paths = self._sync_fixture("sync-needs-review")
        with mock.patch.object(email_sync_apply, "EMAIL_SYNC_AUTHORITY", "needs_review"):
            report = email_sync_apply.apply_plan(
                paths["plan"], paths["snapshot"], paths["metadata"],
                paths["ignore"], paths["applied"], tasks_dir=paths["tasks"],
            )
        content = paths["task"].read_text(encoding="utf-8")
        self.assertNotIn("casey@example.com", content)
        self.assertIn("[email-in] Alex requested fixture review.", content)
        self.assertEqual("needs_review", report["authority"])
        self.assertEqual(1, report["audit"]["deferred_count"])
        self.assertEqual(["Contacts"], report["task_updates"][0]["deferred"])
        self.assertEqual(["Contacts"], report["evaluated_tasks"][0]["deferred"])
        # Human-readable, not just a count: the summary layer can print this.
        self.assertEqual(["T001: Contacts"], report["audit"]["deferred_summary"])
        self.assertEqual(report, json.loads(paths["applied"].read_text(encoding="utf-8")))

    def test_observe_override_writes_nothing(self) -> None:
        import email_sync_apply
        paths = self._sync_fixture("sync-observe")
        before = paths["task"].read_text(encoding="utf-8")
        with mock.patch.object(email_sync_apply, "EMAIL_SYNC_AUTHORITY", "observe"):
            report = email_sync_apply.apply_plan(
                paths["plan"], paths["snapshot"], paths["metadata"],
                paths["ignore"], paths["applied"], tasks_dir=paths["tasks"],
            )
        self.assertEqual(before, paths["task"].read_text(encoding="utf-8"))
        self.assertEqual("observe", report["authority"])

    def test_email_sync_call_site_still_plans_then_gates(self) -> None:
        import email_sync_apply
        update = base_update()
        update["contacts"] = {
            "upsert": [{"name": "Casey", "email": "casey@example.com", "role": "Approver"}],
            "remove": [],
        }
        review = reviewed_states()
        review["contacts"] = "updated"
        update["matching_review"] = review
        content = TASK_TEMPLATE
        planned, planned_report = email_sync_apply.plan_task_update(content, update)
        updated, report = email_sync_apply.restrict_to_authority(
            content, update, planned, planned_report["changes"], "needs_review"
        )
        self.assertIn("[email-in] Alex requested fixture review.", updated)
        self.assertNotIn("casey@example.com", updated)
        self.assertEqual(["Contacts"], report["deferred"])


if __name__ == "__main__":
    unittest.main()
