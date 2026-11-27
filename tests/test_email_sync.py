from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "assistant_brain" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import email_sync  # noqa: E402
import email_sync_apply  # noqa: E402
import email_sync_candidates  # noqa: E402
from email_sync_catalog import TaskCatalog  # noqa: E402
import manage_ignore_candidates  # noqa: E402
import run_email_sync  # noqa: E402
import update_task  # noqa: E402


TASK_TEMPLATE = """# T001: Email Sync Test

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


def snapshot_email(entry_id: str = "E1", conversation_id: str = "C1", folder: str = "Inbox") -> dict:
    return {
        "entry_id": entry_id,
        "conversation_id": conversation_id,
        "subject": "Fixture subject",
        "sender": "Alex <alex@example.com>",
        "to_recipients": [],
        "cc_recipients": [],
        "received_time": "2026-09-18T10:30:00+08:00",
        "folder": folder,
        "body_preview": "Please review the fixture.",
    }


def valid_update(entry_id: str = "E1", conversation_id: str = "C1") -> dict:
    return {
        "task": "T001",
        "source": {
            "entry_id": entry_id,
            "conversation_id": conversation_id,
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
        "matching_review": {
            "scope": "checked-no-change",
            "exclude": "checked-no-change",
            "tags": "checked-no-change",
            "contacts": "checked-no-change",
            "identifiers": "checked-no-change",
        },
    }


class FetchWrapperTests(unittest.TestCase):
    def test_fetch_uses_public_outlook_skill_json_contract(self) -> None:
        payload = json.dumps([snapshot_email()])
        completed = mock.Mock(returncode=0, stdout=payload, stderr="")
        with mock.patch.object(run_email_sync.subprocess, "run", return_value=completed) as runner:
            raw, count = run_email_sync.fetch_recent_json_subprocess(
                days=3,
                timeout_seconds=90,
            )

        command = runner.call_args.args[0]
        self.assertEqual(sys.executable, command[0])
        self.assertEqual(str(run_email_sync.OUTLOOK_SKILL), command[1])
        self.assertEqual(["find-recent", "--days", "3", "--json"], command[2:])
        self.assertEqual(str(run_email_sync.OUTLOOK_SKILL_ROOT), runner.call_args.kwargs["cwd"])
        self.assertEqual("85", runner.call_args.kwargs["env"]["OUTLOOK_SKILL_TIMEOUT"])
        self.assertEqual(1, count)
        self.assertEqual("C1", json.loads(raw)[0]["conversation_id"])

    def test_fetch_rejects_outdated_skill_json_contract(self) -> None:
        payload = json.dumps([{"entry_id": "E1"}])
        completed = mock.Mock(returncode=0, stdout=payload, stderr="")
        with (
            mock.patch.object(run_email_sync.subprocess, "run", return_value=completed),
            self.assertRaisesRegex(RuntimeError, "missing entry_id/conversation_id"),
        ):
            run_email_sync.fetch_recent_json_subprocess(
                days=1,
                timeout_seconds=90,
            )

    def test_sync_has_no_maintenance_modes(self) -> None:
        normal = run_email_sync._parse_sync_args(["--days", "2"])
        self.assertEqual(2, normal.days)
        for removed in (["maintenance", "force-new-run"], ["--skip-fetch"]):
            with self.assertRaises(SystemExit):
                run_email_sync._parse_sync_args(removed)

    def test_artifacts_promote_together_after_success(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            input_path = root / "latest-input.json"
            metadata_path = root / "latest-meta.json"
            output_path = root / "latest.md"

            candidates_path = root / "latest-candidates.json"

            def render(_input: Path, _metadata: Path, output: Path, **kwargs: object) -> None:
                output.write_text("new evidence view", encoding="utf-8")
                candidate_output = kwargs["candidates_output_path"]
                assert isinstance(candidate_output, Path)
                candidate_output.write_text("{}", encoding="utf-8")

            with mock.patch.object(run_email_sync, "run_email_sync", side_effect=render):
                run_email_sync.persist_sync_artifacts(
                    "[]",
                    {"schema_version": 1, "snapshot_id": "S1", "stale": False},
                    input_path,
                    metadata_path,
                    output_path,
                    candidates_path,
                    replace_input=True,
                    timeout_seconds=1,
                )
            self.assertEqual("[]", input_path.read_text(encoding="utf-8"))
            self.assertEqual("S1", json.loads(metadata_path.read_text(encoding="utf-8"))["snapshot_id"])
            self.assertEqual("new evidence view", output_path.read_text(encoding="utf-8"))
            self.assertEqual("{}", candidates_path.read_text(encoding="utf-8"))

    def test_artifact_failure_preserves_last_good_run(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            input_path = root / "latest-input.json"
            metadata_path = root / "latest-meta.json"
            output_path = root / "latest.md"
            input_path.write_text("old input", encoding="utf-8")
            metadata_path.write_text("old metadata", encoding="utf-8")
            output_path.write_text("old output", encoding="utf-8")

            with mock.patch.object(run_email_sync, "run_email_sync", side_effect=RuntimeError("fixture")):
                with self.assertRaises(RuntimeError):
                    run_email_sync.persist_sync_artifacts(
                        "new input",
                        {"schema_version": 1, "snapshot_id": "S2", "stale": False},
                        input_path,
                        metadata_path,
                        output_path,
                        replace_input=True,
                        timeout_seconds=1,
                    )
            self.assertEqual("old input", input_path.read_text(encoding="utf-8"))
            self.assertEqual("old metadata", metadata_path.read_text(encoding="utf-8"))
            self.assertEqual("old output", output_path.read_text(encoding="utf-8"))

    def test_auto_days_uses_watermark_and_caps_at_30(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            meta = root / "latest-meta.json"
            output = root / "latest.md"
            watermark = datetime.now(timezone.utc) - timedelta(days=45)
            meta.write_text(json.dumps({"last_successful_fetch_at": watermark.isoformat()}), encoding="utf-8")
            self.assertEqual(30, run_email_sync._auto_determine_days(meta, output))

    def test_leftover_fetching_run_state_is_reported_not_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state = Path(temp_dir) / "latest-run.json"
            now = datetime.now(timezone.utc)
            state.write_text(json.dumps({
                "run_id": "RUN1",
                "started_at": now.isoformat(),
                "status": "fetching",
            }), encoding="utf-8")
            # A stale run state is a record, not a barrier: it only logs.
            run_email_sync.ensure_single_fetch_allowed(state, now=now)

    def test_completed_run_does_not_block_new_explicit_sync(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            state = Path(temp_dir) / "latest-run.json"
            now = datetime.now(timezone.utc)
            state.write_text(json.dumps({
                "run_id": "RUN0",
                "started_at": now.isoformat(),
                "status": "snapshot-ready",
            }), encoding="utf-8")
            run_email_sync.ensure_single_fetch_allowed(state, now=now)

    def test_main_allows_one_invocation_for_each_completed_explicit_sync(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            input_path = root / "latest-input.json"
            metadata_path = root / "latest-meta.json"
            output_path = root / "latest.md"
            run_state_path = root / "latest-run.json"
            argv = [
                "run_email_sync.py",
                "--days", "1",
                "--input-file", str(input_path),
                "--metadata-file", str(metadata_path),
                "--output-file", str(output_path),
                "--run-state-file", str(run_state_path),
            ]
            def fake_fetch(args: object) -> tuple[str, int, dict[str, object]]:
                return "[]", 0, {
                    "source": "outlook",
                    "stale": False,
                    "stale_reason": "",
                    "fetched_at": "2026-09-20T10:00:00+08:00",
                    "last_successful_fetch_at": "2026-09-20T10:00:00+08:00",
                }

            with (
                mock.patch.object(sys, "argv", argv),
                mock.patch.object(run_email_sync, "fetch_recent_json", side_effect=fake_fetch) as fetch_mock,
                mock.patch.object(run_email_sync, "persist_sync_artifacts"),
            ):
                run_email_sync.main()
                self.assertEqual("snapshot-ready", json.loads(run_state_path.read_text(encoding="utf-8"))["status"])
                run_email_sync.main()

            self.assertEqual(2, fetch_mock.call_count)

    def test_main_waits_for_a_concurrent_fetch_then_runs(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            run_state_path = root / "latest-run.json"
            lock = run_email_sync._fetch_lock_path(run_state_path)
            lock.write_text(json.dumps({
                "run_id": "PEER",
                "host": socket.gethostname(),
                "pid": os.getpid(),  # live: the wait, never a takeover, must happen
                "owner": "root-agent",
            }), encoding="utf-8")
            argv = [
                "run_email_sync.py",
                "--days", "1",
                "--input-file", str(root / "latest-input.json"),
                "--metadata-file", str(root / "latest-meta.json"),
                "--output-file", str(root / "latest.md"),
                "--run-state-file", str(run_state_path),
                "--wait-timeout", "0",
            ]
            with (
                mock.patch.object(sys, "argv", argv),
                mock.patch.object(run_email_sync, "fetch_recent_json", return_value=("[]", 0, {})) as fetch_mock,
                mock.patch.object(run_email_sync, "prepare_sync_artifacts", return_value={}),
                mock.patch.object(run_email_sync, "persist_sync_artifacts"),
                self.assertRaises(SystemExit) as exited,
            ):
                run_email_sync.main()
            self.assertEqual(1, exited.exception.code)
            fetch_mock.assert_called_once()  # the peer was waited for, not failed fast
            self.assertTrue(lock.exists())  # a timed-out waiter never steals the lock

    def test_fetch_lock_waits_for_live_owner_then_takes_it(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            lock = Path(temp_dir) / "latest-run.json.lock"
            lock.write_text(json.dumps({
                "run_id": "PEER",
                "host": socket.gethostname(),
                "pid": os.getpid(),
            }), encoding="utf-8")
            owner_pid = os.getpid()
            def release_after_wait(seconds: float) -> None:
                del seconds
                if owner_pid:
                    lock.unlink(missing_ok=True)
            threading.Timer(0.3, release_after_wait, (0,)).start()
            note = run_email_sync.acquire_fetch_lock(
                lock, wait_timeout_seconds=10, poll_seconds=0.05,
            )
            self.assertIn("waited", note)
            run_email_sync.release_fetch_lock(lock)
            self.assertFalse(lock.exists())

    def test_abandoned_fetch_lock_of_dead_pid_is_taken_over_at_once(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            lock = Path(temp_dir) / "latest-run.json.lock"
            dead = subprocess.Popen([sys.executable, "-c", "pass"])
            dead.wait()
            lock.write_text(json.dumps({
                "run_id": "CRASHED",
                "host": socket.gethostname(),
                "pid": dead.pid,
            }), encoding="utf-8")
            started = time.monotonic()
            note = run_email_sync.acquire_fetch_lock(lock, wait_timeout_seconds=30)
            self.assertEqual("", note)  # no waiting at all
            self.assertLess(time.monotonic() - started, 20)
            run_email_sync.release_fetch_lock(lock)

    def test_stale_fetch_lock_is_taken_over(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            lock = Path(temp_dir) / "latest-run.json.lock"
            lock.write_text("{}", encoding="utf-8")
            stale = time.time() - run_email_sync.FETCH_LOCK_MAX_AGE_SECONDS - 1
            os.utime(lock, (stale, stale))
            run_email_sync.acquire_fetch_lock(lock)
            run_email_sync.release_fetch_lock(lock)


class EvidencePreparationTests(unittest.TestCase):
    def _catalog(self) -> TaskCatalog:
        return TaskCatalog(
            tasks={
                "T001": {
                    "task": "T001",
                    "title": "DO188 India delivery",
                    "path": "assistant_brain/tasks/T001-do188.md",
                    "lifecycle": "active",
                    "status": "In Progress",
                    "priority": "P1",
                    "geo": "India",
                    "due": "2026-10-01",
                    "scope": "Q4 India DO188",
                    "exclude": "China",
                    "contacts": [{"name": "Alex", "email": "alex@example.com", "role": "Vendor"}],
                    "identifiers": {"DO188"},
                    "lexical_terms": {"india", "delivery", "DO188"},
                    "exclusion_terms": {"china"},
                    "entry_ids": set(),
                    "conversation_ids": {"C1"},
                    "timeline_tail": [],
                },
                "T099": {
                    "task": "T099",
                    "title": "Archived fixture",
                    "path": "assistant_brain/tasks/history/T099-fixture.md",
                    "lifecycle": "archived",
                    "status": "Completed",
                    "priority": "",
                    "geo": "",
                    "due": "",
                    "scope": "",
                    "exclude": "",
                    "contacts": [],
                    "identifiers": set(),
                    "lexical_terms": set(),
                    "exclusion_terms": set(),
                    "entry_ids": {"OLD"},
                    "conversation_ids": {"C99"},
                },
            },
            email_to_tasks={"alex@example.com": {"T001"}},
            name_to_tasks={"alex": {"T001"}},
        )

    def test_conversation_and_contact_are_evidence_not_confidence(self) -> None:
        email = {**snapshot_email(), "subject": "DO188 India schedule"}
        payload = email_sync_candidates.prepare_candidate_payload(
            [email], self._catalog(), {"snapshot_id": "S1", "stale": False}, set()
        )
        item = payload["emails"][0]
        self.assertEqual("review", item["review_status"])
        self.assertEqual(["T001"], item["evidence"]["conversation_tasks"])
        self.assertEqual("T001", item["candidate_tasks"][0]["task"])
        self.assertTrue(any("ConversationID" in reason for reason in item["candidate_tasks"][0]["reasons"]))
        self.assertNotIn("confidence", item["candidate_tasks"][0])

    def test_entry_id_seeds_conversation_migration(self) -> None:
        catalog = self._catalog()
        catalog.tasks["T001"]["entry_ids"] = {"E1"}
        catalog.tasks["T001"]["conversation_ids"] = set()
        mapping = email_sync_candidates.build_conversation_index([snapshot_email()], catalog)
        self.assertEqual({"T001"}, mapping["C1"])

    def test_archived_exact_entry_is_filtered_without_task_evaluation(self) -> None:
        email = {
            **snapshot_email("OLD", "C99"),
            "sender": "Casey <casey@example.com>",
            "subject": "Archived follow-up",
        }
        payload = email_sync_candidates.prepare_candidate_payload(
            [email], self._catalog(), {"snapshot_id": "S1", "stale": False}, set()
        )
        item = payload["emails"][0]
        self.assertEqual("filtered", item["review_status"])
        self.assertEqual(["T099"], item["evidence"]["archived_entry_tasks"])
        self.assertEqual([], item["candidate_tasks"])

    def test_archived_conversation_is_context_only_not_a_candidate(self) -> None:
        email = {
            **snapshot_email("NEW", "C99"),
            "sender": "Casey <casey@example.com>",
            "subject": "New action on completed thread",
        }
        payload = email_sync_candidates.prepare_candidate_payload(
            [email], self._catalog(), {"snapshot_id": "S1", "stale": False}, set()
        )
        item = payload["emails"][0]
        self.assertEqual("review", item["review_status"])
        self.assertEqual(["T099"], item["evidence"]["archived_conversation_tasks"])
        self.assertEqual([], item["candidate_tasks"])
        self.assertNotIn("T099", item["evidence"]["conversation_tasks"])

    def test_only_strict_noise_is_filtered_and_calendar_stays_visible(self) -> None:
        emails = [
            {**snapshot_email("N1", "CN"), "subject": "Automatic reply: out of office"},
            {
                **snapshot_email("CAL", "CC"),
                "subject": "Invitation: DO188 planning",
                "message_class": "IPM.Schedule.Meeting.Request",
                "meeting_status": "meeting_request",
            },
            snapshot_email("U1", "CU"),
            {
                **snapshot_email("WEB", "CW"),
                "subject": "You're invited: webinar for learning leaders",
                "sender": "noreply@example.com",
            },
        ]
        payload = email_sync_candidates.prepare_candidate_payload(
            emails, self._catalog(), {"snapshot_id": "S1", "stale": False}, set()
        )
        self.assertEqual("filtered", payload["emails"][0]["review_status"])
        self.assertEqual("review", payload["emails"][1]["review_status"])
        self.assertEqual("calendar", payload["emails"][1]["message_type"])
        self.assertEqual("review", payload["emails"][2]["review_status"])
        self.assertEqual("review", payload["emails"][3]["review_status"])

    def test_exact_ignore_pool_entry_is_suppressed_but_unmatched_is_not(self) -> None:
        emails = [snapshot_email("IGN", "CI"), snapshot_email("OPEN", "CO")]
        empty = TaskCatalog(tasks={}, email_to_tasks={}, name_to_tasks={})
        payload = email_sync_candidates.prepare_candidate_payload(
            emails, empty, {"snapshot_id": "S1", "stale": False}, {"IGN"}
        )
        self.assertEqual("ignored", payload["emails"][0]["review_status"])
        self.assertEqual("review", payload["emails"][1]["review_status"])
        self.assertEqual([], payload["emails"][1]["candidate_tasks"])

    def test_snapshot_metadata_count_must_match_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            snapshot = root / "input.json"
            metadata = root / "meta.json"
            raw = json.dumps([snapshot_email()])
            snapshot.write_text(raw, encoding="utf-8")
            metadata.write_text(json.dumps({
                "schema_version": 1,
                "snapshot_id": hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16],
                "stale": False,
                "email_count": 2,
            }), encoding="utf-8")
            with self.assertRaisesRegex(email_sync.EvidenceBundleError, "email_count"):
                email_sync.build_evidence_bundle(snapshot, metadata)

    def test_generated_candidate_contract_is_schema_valid(self) -> None:
        payload = email_sync_candidates.prepare_candidate_payload(
            [snapshot_email()], self._catalog(), {"snapshot_id": "S1", "stale": False}, set()
        )
        email_sync.validate_candidate_payload(payload)

    def test_processor_does_not_write_ignore_pool(self) -> None:
        emails = [
            snapshot_email("UNMATCHED", "CU"),
            {**snapshot_email("NOISE", "CN"), "subject": "Automatic reply: out of office"},
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            input_file = root / "input.json"
            output_file = root / "output.md"
            candidates_file = root / "candidates.json"
            input_file.write_text(json.dumps(emails), encoding="utf-8")
            sentinel_pool = {"updated_at": None, "candidates": {}}
            empty = TaskCatalog(tasks={}, email_to_tasks={}, name_to_tasks={})
            with (
                mock.patch.object(email_sync, "build_task_catalog", return_value=empty),
                mock.patch.object(email_sync, "load_ignore_candidates", return_value=sentinel_pool),
                mock.patch.object(email_sync, "cleanup_old_results"),
                mock.patch.object(
                    sys,
                    "argv",
                    [
                        "email_sync.py", "--input-file", str(input_file),
                        "--output-file", str(output_file),
                        "--candidates-file", str(candidates_file),
                    ],
                ),
            ):
                email_sync.main()
            bundle = json.loads(candidates_file.read_text(encoding="utf-8"))
            self.assertEqual(["review", "filtered"], [item["review_status"] for item in bundle["emails"]])
            self.assertEqual({}, sentinel_pool["candidates"])


class TaskUpdateTests(unittest.TestCase):
    def test_timestamp_tag_entry_and_conversation_marker(self) -> None:
        updated, report = update_task.plan_task_update(TASK_TEMPLATE, valid_update())
        self.assertTrue(report["updated"])
        self.assertIn("**Fri Sep 18, 2026** [email-in]", updated)
        self.assertIn("<!-- email:E1 --> <!-- conversation:C1 -->", updated)
        self.assertIn("🎯 to Alex: Review fixture", updated)

    def test_entry_id_and_direction_tag_consistency_are_required(self) -> None:
        missing = valid_update()
        missing["source"]["entry_id"] = ""
        with self.assertRaises(update_task.TaskUpdateError):
            update_task.validate_task_update(missing)
        wrong_direction = valid_update()
        wrong_direction["source"]["direction"] = "out"
        with self.assertRaises(update_task.TaskUpdateError):
            update_task.validate_task_update(wrong_direction)

    def test_duplicate_timeline_still_allows_new_ask_and_is_idempotent(self) -> None:
        first_update = valid_update()
        first_update["asks"]["add_my_actions"] = []
        once, _ = update_task.plan_task_update(TASK_TEMPLATE, first_update)
        second_update = valid_update()
        twice, report = update_task.plan_task_update(once, second_update)
        self.assertEqual(1, twice.count("<!-- email:E1 -->"))
        self.assertIn("+Ask My Actions", report["changes"])
        third, third_report = update_task.plan_task_update(twice, second_update)
        self.assertEqual(twice, third)
        self.assertFalse(third_report["updated"])

    def test_matching_review_is_mandatory_and_strict(self) -> None:
        missing = valid_update()
        del missing["matching_review"]
        with self.assertRaisesRegex(update_task.TaskUpdateError, "matching_review is required"):
            update_task.validate_task_update(missing)

        invalid = valid_update()
        invalid["matching_review"]["scope"] = "skipped"
        with self.assertRaisesRegex(update_task.TaskUpdateError, "matching_review.scope"):
            update_task.validate_task_update(invalid)

    def test_matching_metadata_fields_are_updated_idempotently(self) -> None:
        update = valid_update()
        update["timeline"] = None
        update["asks"] = {}
        update["fields"] = {
            "Category": "Planning",
            "Geo": "India",
            "EPD": "1037118",
            "Scope": "Red Hat Ascend India launch coordination.",
            "Exclude": "Paid course delivery and procurement.",
        }
        update["tags"] = {"add": ["Red Hat", "1037118"], "remove": ["Fixture", "Review"]}
        update["contacts"] = {
            "upsert": [{"name": "Prantar Deka", "email": "prantar@example.com", "role": "Requester"}],
            "remove": ["alex@example.com"],
        }
        update["raci"] = {
            "upsert": [{"name": "Prantar Deka", "email": "prantar@example.com", "role": "A"}],
            "remove": ["alex@example.com"],
        }
        update["notes"] = {"add": ["Matching metadata refreshed from the source message."]}
        update["matching_review"] = {key: "updated" for key in update["matching_review"]}

        once, report = update_task.plan_task_update(TASK_TEMPLATE, update)
        self.assertTrue(report["updated"])
        self.assertIn("**Category:** Planning", once)
        self.assertIn("**Geo:** India", once)
        self.assertIn("**EPD:** 1037118", once)
        self.assertIn("**Scope:** Red Hat Ascend India launch coordination.", once)
        self.assertIn("**Exclude:** Paid course delivery and procurement.", once)
        self.assertIn("`Red Hat`, `1037118`", once)
        self.assertNotIn("alex@example.com", once)
        self.assertIn("Prantar Deka <prantar@example.com>", once)
        self.assertIn("- Matching metadata refreshed from the source message.", once)

        twice, second_report = update_task.plan_task_update(once, update)
        self.assertEqual(once, twice)
        self.assertFalse(second_report["updated"])

    def test_tag_limit_and_contact_shapes_are_enforced(self) -> None:
        update = valid_update()
        update["tags"] = {"add": ["A", "B", "C"], "remove": []}
        update["matching_review"]["tags"] = "updated"
        with self.assertRaisesRegex(update_task.TaskUpdateError, "at most 4 tags"):
            update_task.plan_task_update(TASK_TEMPLATE, update)

        invalid_contact = valid_update()
        invalid_contact["contacts"] = {
            "upsert": [{"name": "Alex", "email": "not-an-email", "role": "Requester"}],
            "remove": [],
        }
        with self.assertRaises(update_task.TaskUpdateError):
            update_task.validate_task_update(invalid_contact)

    def test_scope_priority_and_minimum_tag_contract_are_enforced(self) -> None:
        invalid_scope = valid_update()
        invalid_scope["fields"] = {"Scope": "TBD"}
        invalid_scope["matching_review"]["scope"] = "updated"
        with self.assertRaisesRegex(update_task.TaskUpdateError, "positive, non-placeholder"):
            update_task.validate_task_update(invalid_scope)

        negative_scope = valid_update()
        negative_scope["fields"] = {"Scope": "Ascend launch, NOT course delivery."}
        negative_scope["matching_review"]["scope"] = "updated"
        with self.assertRaisesRegex(update_task.TaskUpdateError, "positive wording"):
            update_task.validate_task_update(negative_scope)

        invalid_priority = valid_update()
        invalid_priority["fields"] = {"Priority": "urgent"}
        with self.assertRaisesRegex(update_task.TaskUpdateError, "P1, P2, or P3"):
            update_task.validate_task_update(invalid_priority)

        no_tags = valid_update()
        no_tags["tags"] = {"add": [], "remove": ["Fixture", "Review"]}
        no_tags["matching_review"]["tags"] = "updated"
        with self.assertRaisesRegex(update_task.TaskUpdateError, "at least 1 tag"):
            update_task.plan_task_update(TASK_TEMPLATE, no_tags)

    def test_asks_and_current_state_can_be_completed(self) -> None:
        content = TASK_TEMPLATE.replace(
            "### My Actions\n",
            "### My Actions\n- [ ] {Due: TBD} 🎯 to Alex: Review fixture\n",
        ).replace(
            "### Waiting on Others\n",
            "### Waiting on Others\n- {Due: TBD} ⏳ Casey: Approve fixture\n",
        )
        update = valid_update()
        update["timeline"] = None
        update["asks"] = {
            "add_my_actions": [], "add_waiting": [],
            "complete_my_actions": ["Review fixture"], "remove_waiting": ["Approve fixture"],
        }
        update["current_state"] = {"add": [], "complete": ["Review request"]}
        updated, _ = update_task.plan_task_update(content, update)
        self.assertIn("[x] {Due: TBD} 🎯 to Alex: Review fixture", updated)
        self.assertNotIn("Approve fixture", updated)
        self.assertIn("- [x] Review request", updated)

        for key, section in (("complete_my_actions", "asks"), ("remove_waiting", "asks"), ("complete", "current_state")):
            miss = valid_update()
            miss["timeline"] = None
            miss["asks"] = {"add_my_actions": [], "add_waiting": [], "complete_my_actions": [], "remove_waiting": []}
            miss["current_state"] = {"add": [], "complete": []}
            miss[section][key] = ["No such item"]
            with self.assertRaisesRegex(update_task.TaskUpdateError, "matched no line"):
                update_task.plan_task_update(content, miss)

    def test_contact_remove_matches_whole_addresses_not_substrings(self) -> None:
        content = TASK_TEMPLATE.replace(
            "- **Requester:** Alex <alex@example.com>",
            "- **Requester:** Yang <yang@cn.ibm.com>\n- **Vendor:** Hongyang <hongyang@cn.ibm.com>",
        ).replace(
            "| Alex <alex@example.com> | A |",
            "| Yang <yang@cn.ibm.com> | A |\n| Hongyang <hongyang@cn.ibm.com> | C |",
        )
        update = valid_update()
        update["timeline"] = None
        update["asks"] = {}
        update["contacts"] = {"upsert": [], "remove": ["yang@cn.ibm.com"]}
        update["raci"] = {"upsert": [], "remove": ["yang@cn.ibm.com"]}
        update["matching_review"]["contacts"] = "updated"
        updated, report = update_task.plan_task_update(content, update)
        self.assertIn("Contacts", report["changes"])
        self.assertIn("RACI", report["changes"])
        self.assertNotIn("**Requester:** Yang <yang@cn.ibm.com>", updated)
        self.assertNotIn("| Yang <yang@cn.ibm.com> | A |", updated)
        self.assertIn("**Vendor:** Hongyang <hongyang@cn.ibm.com>", updated)
        self.assertIn("| Hongyang <hongyang@cn.ibm.com> | C |", updated)

    def test_contact_upsert_does_not_overwrite_longer_address(self) -> None:
        content = TASK_TEMPLATE.replace(
            "- **Requester:** Alex <alex@example.com>",
            "- **Vendor:** Hongyang <hongyang@cn.ibm.com>",
        )
        update = valid_update()
        update["timeline"] = None
        update["asks"] = {}
        update["contacts"] = {
            "upsert": [{"name": "Yang", "email": "yang@cn.ibm.com", "role": "Requester"}],
            "remove": [],
        }
        update["matching_review"]["contacts"] = "updated"
        updated, _ = update_task.plan_task_update(content, update)
        self.assertIn("**Vendor:** Hongyang <hongyang@cn.ibm.com>", updated)
        self.assertIn("**Requester:** Yang <yang@cn.ibm.com>", updated)

    def test_email_derived_text_cannot_plant_marker_comments(self) -> None:
        injected = valid_update()
        injected["timeline"]["summary"] = "Approved <!-- email:FAKE --> inline"
        with self.assertRaisesRegex(update_task.TaskUpdateError, "HTML comment"):
            update_task.validate_task_update(injected)

        ask = valid_update()
        ask["timeline"] = None
        ask["asks"]["add_my_actions"][0]["text"] = "Do it <!-- conversation:FAKE -->"
        with self.assertRaisesRegex(update_task.TaskUpdateError, "HTML comment"):
            update_task.validate_task_update(ask)


class IgnoreManagerTests(unittest.TestCase):
    def test_missing_snapshot_entry_fails_without_outlook_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            snapshot = Path(temp_dir) / "input.json"
            snapshot.write_text("[]", encoding="utf-8")
            pool = {"updated_at": None, "candidates": {}}
            self.assertEqual(1, manage_ignore_candidates.cmd_add(pool, "MISSING", "No action", snapshot))
            self.assertEqual({}, pool["candidates"])

    def test_strict_load_rejects_corrupt_pool(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            pool_file = Path(temp_dir) / "ignore.json"
            pool_file.write_text("{not-json", encoding="utf-8")
            with self.assertRaises(ValueError):
                manage_ignore_candidates.load_pool(pool_file, strict=True)

    def test_cleanup_accepts_legacy_naive_timestamps(self) -> None:
        candidates = {
            "E1": {"last_seen_at": datetime.now().replace(microsecond=0).isoformat()},
        }
        self.assertIn("E1", manage_ignore_candidates.cleanup_candidates(candidates))

    def test_add_preserves_conversation_and_saves_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            pool_file = Path(temp_dir) / "ignore.json"
            pool = {"updated_at": None, "candidates": {}}
            candidate = manage_ignore_candidates.add_candidate(pool, snapshot_email(), "Informational only")
            manage_ignore_candidates.save_pool(pool, pool_file)
            stored = json.loads(pool_file.read_text(encoding="utf-8"))
            self.assertEqual("C1", candidate["conversation_id"])
            self.assertEqual("semantic_classifier", stored["candidates"]["E1"]["source_section"])
            self.assertFalse(any(pool_file.parent.glob("*.tmp")))


class ApplyPlanTests(unittest.TestCase):
    def _fixture(self, root: Path, *, stale: bool = False, snapshot_id: str | None = None) -> dict[str, Path]:
        tasks = root / "tasks"
        tasks.mkdir()
        task = tasks / "T001-email-sync-test.md"
        task.write_text(TASK_TEMPLATE, encoding="utf-8")
        snapshot = root / "latest-input.json"
        snapshot_text = json.dumps([snapshot_email()])
        snapshot.write_text(snapshot_text, encoding="utf-8")
        effective_snapshot_id = snapshot_id or hashlib.sha256(snapshot_text.encode("utf-8")).hexdigest()[:16]
        metadata = root / "latest-meta.json"
        metadata.write_text(json.dumps({
            "schema_version": 1,
            "snapshot_id": effective_snapshot_id,
            "stale": stale,
            "stale_reason": "fixture",
        }), encoding="utf-8")
        plan = root / "latest-plan.json"
        plan.write_text(json.dumps({
            "schema_version": 1,
            "snapshot_id": effective_snapshot_id,
            "evaluated_tasks": ["T001"],
            "task_updates": [valid_update()],
            "ignore": [],
            "unresolved": [],
        }), encoding="utf-8")
        return {
            "tasks": tasks, "task": task, "snapshot": snapshot, "metadata": metadata,
            "plan": plan, "ignore": root / "ignore.json", "applied": root / "applied.json",
        }

    def test_rejects_stale_snapshot_and_snapshot_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir), stale=True)
            original = paths["task"].read_text(encoding="utf-8")
            with self.assertRaises(email_sync_apply.SyncPlanError):
                email_sync_apply.apply_plan(
                    paths["plan"], paths["snapshot"], paths["metadata"], paths["ignore"], paths["applied"],
                    tasks_dir=paths["tasks"],
                )
            self.assertEqual(original, paths["task"].read_text(encoding="utf-8"))

        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            plan = json.loads(paths["plan"].read_text(encoding="utf-8"))
            plan["snapshot_id"] = "WRONG"
            paths["plan"].write_text(json.dumps(plan), encoding="utf-8")
            with self.assertRaises(email_sync_apply.SyncPlanError):
                email_sync_apply.apply_plan(
                    paths["plan"], paths["snapshot"], paths["metadata"], paths["ignore"], paths["applied"],
                    tasks_dir=paths["tasks"],
                )

    def test_validates_all_updates_before_any_write(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            original = paths["task"].read_text(encoding="utf-8")
            plan = json.loads(paths["plan"].read_text(encoding="utf-8"))
            invalid = valid_update()
            invalid["task"] = "T999"
            plan["task_updates"].append(invalid)
            paths["plan"].write_text(json.dumps(plan), encoding="utf-8")
            with self.assertRaises(email_sync_apply.SyncPlanError):
                email_sync_apply.apply_plan(
                    paths["plan"], paths["snapshot"], paths["metadata"], paths["ignore"], paths["applied"],
                    tasks_dir=paths["tasks"],
                )
            self.assertEqual(original, paths["task"].read_text(encoding="utf-8"))
            self.assertFalse(paths["applied"].exists())

    def test_success_applies_task_ignore_and_report(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            second = snapshot_email("E2", "C2")
            snapshot_text = json.dumps([snapshot_email(), second])
            paths["snapshot"].write_text(snapshot_text, encoding="utf-8")
            snapshot_id = hashlib.sha256(snapshot_text.encode("utf-8")).hexdigest()[:16]
            metadata = json.loads(paths["metadata"].read_text(encoding="utf-8"))
            metadata["snapshot_id"] = snapshot_id
            paths["metadata"].write_text(json.dumps(metadata), encoding="utf-8")
            plan = json.loads(paths["plan"].read_text(encoding="utf-8"))
            plan["snapshot_id"] = snapshot_id
            plan["ignore"] = [{"entry_id": "E2", "reason": "Informational notice; no task or action."}]
            paths["plan"].write_text(json.dumps(plan), encoding="utf-8")
            report = email_sync_apply.apply_plan(
                paths["plan"], paths["snapshot"], paths["metadata"], paths["ignore"], paths["applied"],
                tasks_dir=paths["tasks"],
            )
            self.assertIn("<!-- conversation:C1 -->", paths["task"].read_text(encoding="utf-8"))
            self.assertIn("E2", json.loads(paths["ignore"].read_text(encoding="utf-8"))["candidates"])
            self.assertEqual(json.loads(paths["metadata"].read_text(encoding="utf-8"))["snapshot_id"], report["snapshot_id"])
            self.assertEqual(1, report["audit"]["task_files_modified"])
            self.assertEqual(report, json.loads(paths["applied"].read_text(encoding="utf-8")))

    def test_atomic_apply_can_refresh_matching_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            plan = json.loads(paths["plan"].read_text(encoding="utf-8"))
            update = plan["task_updates"][0]
            update["fields"] = {"EPD": "1037118", "Scope": "Updated fixture scope.", "Exclude": "Noise."}
            update["tags"] = {"add": ["1037118"], "remove": ["Review"]}
            update["contacts"] = {
                "upsert": [{"name": "Casey", "email": "casey@example.com", "role": "Approver"}],
                "remove": [],
            }
            update["raci"] = {
                "upsert": [{"name": "Casey", "email": "casey@example.com", "role": "C"}],
                "remove": [],
            }
            update["notes"] = {"add": ["Metadata refreshed atomically."]}
            update["matching_review"] = {key: "updated" for key in update["matching_review"]}
            paths["plan"].write_text(json.dumps(plan), encoding="utf-8")

            report = email_sync_apply.apply_plan(
                paths["plan"], paths["snapshot"], paths["metadata"], paths["ignore"], paths["applied"],
                tasks_dir=paths["tasks"],
            )
            content = paths["task"].read_text(encoding="utf-8")
            self.assertIn("**EPD:** 1037118", content)
            self.assertIn("Casey <casey@example.com>", content)
            self.assertIn("Metadata refreshed atomically.", content)
            self.assertEqual(1, report["audit"]["task_files_modified"])

    def test_snapshot_content_must_match_metadata_hash(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            changed = [snapshot_email(), snapshot_email("E2", "C2")]
            paths["snapshot"].write_text(json.dumps(changed), encoding="utf-8")
            with self.assertRaises(email_sync_apply.SyncPlanError):
                email_sync_apply.apply_plan(
                    paths["plan"], paths["snapshot"], paths["metadata"], paths["ignore"], paths["applied"],
                    tasks_dir=paths["tasks"],
                )

    def test_corrupt_ignore_pool_rejects_before_task_write(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            original = paths["task"].read_text(encoding="utf-8")
            paths["ignore"].write_text("{not-json", encoding="utf-8")
            with self.assertRaises(email_sync_apply.SyncPlanError):
                email_sync_apply.apply_plan(
                    paths["plan"], paths["snapshot"], paths["metadata"], paths["ignore"], paths["applied"],
                    tasks_dir=paths["tasks"],
                )
            self.assertEqual(original, paths["task"].read_text(encoding="utf-8"))
            self.assertFalse(paths["applied"].exists())

    def test_archived_tasks_cannot_be_evaluated_or_mutated(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            paths = self._fixture(root)
            paths["task"].unlink()
            archive = paths["tasks"] / "history" / "2026-Q3"
            archive.mkdir(parents=True)
            archived_task = archive / "T001-email-sync-test.md"
            archived_task.write_text(TASK_TEMPLATE, encoding="utf-8")

            plan = json.loads(paths["plan"].read_text(encoding="utf-8"))
            plan["task_updates"] = []
            paths["plan"].write_text(json.dumps(plan), encoding="utf-8")
            with self.assertRaisesRegex(email_sync_apply.SyncPlanError, "Invalid evaluated_tasks"):
                email_sync_apply.apply_plan(
                    paths["plan"], paths["snapshot"], paths["metadata"], paths["ignore"], paths["applied"],
                    tasks_dir=paths["tasks"],
                )
            self.assertFalse(paths["applied"].exists())

    def test_published_schema_is_executed_not_only_documented(self) -> None:
        schema = json.loads((ROOT / "assistant_brain/formats/email_sync_plan.schema.json").read_text(encoding="utf-8"))
        schema["properties"]["snapshot_id"]["minLength"] = 10
        with self.assertRaisesRegex(email_sync_apply.SyncPlanError, "Plan schema validation failed"):
            email_sync_apply.validate_plan_shape({
                "schema_version": 1,
                "snapshot_id": "short",
                "evaluated_tasks": [],
                "task_updates": [],
                "ignore": [],
            }, schema=schema)

    def test_apply_has_no_stale_override(self) -> None:
        email_sync_apply._parse_apply_args([])
        for removed in (["maintenance", "apply-stale"], ["--allow-stale"]):
            with self.assertRaises(SystemExit):
                email_sync_apply._parse_apply_args(removed)

    def test_every_review_email_needs_an_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            snapshot_id = json.loads(paths["metadata"].read_text(encoding="utf-8"))["snapshot_id"]
            candidates = paths["snapshot"].parent / "latest-candidates.json"
            candidates.write_text(json.dumps({
                "snapshot_id": snapshot_id,
                "emails": [
                    {"entry_id": "E1", "review_status": "review"},
                    {"entry_id": "E9", "review_status": "review"},
                    {"entry_id": "E8", "review_status": "filtered"},
                ],
            }), encoding="utf-8")
            original = paths["task"].read_text(encoding="utf-8")
            with self.assertRaisesRegex(email_sync_apply.SyncPlanError, "1 review email"):
                email_sync_apply.apply_plan(
                    paths["plan"], paths["snapshot"], paths["metadata"], paths["ignore"], paths["applied"],
                    tasks_dir=paths["tasks"], candidates_file=candidates,
                )
            self.assertEqual(original, paths["task"].read_text(encoding="utf-8"))

            candidates.write_text(json.dumps({
                "snapshot_id": snapshot_id,
                "emails": [{"entry_id": "E1", "review_status": "review"}],
            }), encoding="utf-8")
            report = email_sync_apply.apply_plan(
                paths["plan"], paths["snapshot"], paths["metadata"], paths["ignore"], paths["applied"],
                tasks_dir=paths["tasks"], candidates_file=candidates,
            )
            self.assertEqual(1, report["audit"]["task_updates_requested"])

    def test_plan_schema_document_and_adapters_are_canonical(self) -> None:
        schema = json.loads((ROOT / "assistant_brain/formats/email_sync_plan.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(1, schema["properties"]["schema_version"]["const"])
        self.assertIn("evaluated_tasks", schema["required"])
        self.assertIn("task_updates", schema["required"])
        email_sync_apply.validate_plan_shape({
            "schema_version": 1,
            "snapshot_id": "S1",
            "evaluated_tasks": ["T001"],
            "task_updates": [],
            "ignore": [],
        })
        with self.assertRaises(email_sync_apply.SyncPlanError):
            email_sync_apply.validate_plan_shape({
                "schema_version": 1,
                "snapshot_id": "S1",
                "evaluated_tasks": [],
                "task_updates": [],
                "ignore": [],
                "unexpected": True,
            })
        invalid_nested = valid_update()
        invalid_nested["asks"]["add_my_actions"][0]["unexpected"] = True
        with self.assertRaises(email_sync_apply.SyncPlanError):
            email_sync_apply.validate_plan_shape({
                "schema_version": 1,
                "snapshot_id": "S1",
                "evaluated_tasks": ["T001"],
                "task_updates": [invalid_nested],
                "ignore": [],
            })
        canonical = (ROOT / "assistant_brain/agents/email-classifier.md").read_text(encoding="utf-8")
        self.assertIn("**Never run `run_email_sync.py`**", canonical)
        self.assertIn("Don't open anything under `assistant_brain/tasks/history/`", canonical)
        self.assertIn("get-email <EntryID>", canonical)
        self.assertIn("py -3 assistant_brain/scripts/email_sync_apply.py", canonical)
        workflow = (ROOT / "assistant_brain/workflows/EMAIL_WORKFLOW.md").read_text(encoding="utf-8")
        self.assertIn("**Fetch once.**", workflow)
        self.assertIn("exactly once", workflow)
        self.assertIn("Spawn exactly one `email-classifier`", workflow)
        prompt = (ROOT / "assistant_brain/prompts/SYSTEM_PROMPT.md").read_text(encoding="utf-8")
        self.assertIn("assistant_brain/workflows/EMAIL_WORKFLOW.md", prompt)
        for entrypoint in (".claude/agents/email-classifier.md",):
            text = (ROOT / entrypoint).read_text(encoding="utf-8")
            self.assertIn("assistant_brain/agents/email-classifier.md", text)
            self.assertNotIn("update_task.py", text)
            self.assertNotIn("Step 1: Semantic Matching", text)

    def test_plan_rejects_duplicate_outcomes_for_one_email(self) -> None:
        base = {
            "schema_version": 1,
            "snapshot_id": "S1",
            "evaluated_tasks": ["T001"],
            "task_updates": [valid_update()],
            "ignore": [],
            "unresolved": [],
        }
        duplicate_task = json.loads(json.dumps(base))
        duplicate_task["task_updates"].append(valid_update())
        with self.assertRaises(email_sync_apply.SyncPlanError):
            email_sync_apply.validate_plan_shape(duplicate_task)

        duplicate_ignore = json.loads(json.dumps(base))
        duplicate_ignore["task_updates"] = []
        duplicate_ignore["ignore"] = [
            {"entry_id": "E1", "reason": "Informational"},
            {"entry_id": "E1", "reason": "Still informational"},
        ]
        with self.assertRaises(email_sync_apply.SyncPlanError):
            email_sync_apply.validate_plan_shape(duplicate_ignore)

        duplicate_unresolved = json.loads(json.dumps(base))
        duplicate_unresolved["task_updates"] = []
        duplicate_unresolved["unresolved"] = [
            {"entry_id": "E1", "reason": "Review", "task_candidates": []},
            {"entry_id": "E1", "reason": "Review again", "task_candidates": []},
        ]
        with self.assertRaises(email_sync_apply.SyncPlanError):
            email_sync_apply.validate_plan_shape(duplicate_unresolved)

    def test_one_email_can_update_multiple_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            second_task = paths["tasks"] / "T002-second-task.md"
            second_task.write_text(TASK_TEMPLATE.replace("T001", "T002"), encoding="utf-8")
            plan = json.loads(paths["plan"].read_text(encoding="utf-8"))
            second_update = valid_update()
            second_update["task"] = "T002"
            second_update["timeline"]["summary"] = "Alex requested the same fixture review for the second task."
            plan["evaluated_tasks"].append("T002")
            plan["task_updates"].append(second_update)
            paths["plan"].write_text(json.dumps(plan), encoding="utf-8")

            report = email_sync_apply.apply_plan(
                paths["plan"], paths["snapshot"], paths["metadata"], paths["ignore"], paths["applied"],
                tasks_dir=paths["tasks"],
            )

            self.assertEqual(2, report["audit"]["task_updates_requested"])
            self.assertIn("<!-- email:E1 -->", paths["task"].read_text(encoding="utf-8"))
            self.assertIn("<!-- email:E1 -->", second_task.read_text(encoding="utf-8"))

    def test_task_ignore_overlap_rejects_before_write(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            original = paths["task"].read_text(encoding="utf-8")
            plan = json.loads(paths["plan"].read_text(encoding="utf-8"))
            plan["ignore"] = [{"entry_id": "E1", "reason": "Incorrect duplicate outcome"}]
            paths["plan"].write_text(json.dumps(plan), encoding="utf-8")
            with self.assertRaises(email_sync_apply.SyncPlanError):
                email_sync_apply.apply_plan(
                    paths["plan"], paths["snapshot"], paths["metadata"], paths["ignore"], paths["applied"],
                    tasks_dir=paths["tasks"],
                )
            self.assertEqual(original, paths["task"].read_text(encoding="utf-8"))
            self.assertFalse(paths["ignore"].exists())
            self.assertFalse(paths["applied"].exists())


    def test_rejects_task_file_changed_underneath_the_plan(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = self._fixture(Path(temp_dir))
            original_planner = update_task.plan_task_update

            def concurrent_writer(content: str, update: dict):
                # Simulate an editor saving the task file mid-validation.
                paths["task"].write_text(content + "\nConcurrent edit.\n", encoding="utf-8")
                return original_planner(content, update)

            with mock.patch.object(email_sync_apply, "plan_task_update", side_effect=concurrent_writer):
                with self.assertRaisesRegex(email_sync_apply.SyncPlanError, "changed on disk"):
                    email_sync_apply.apply_plan(
                        paths["plan"], paths["snapshot"], paths["metadata"], paths["ignore"], paths["applied"],
                        tasks_dir=paths["tasks"],
                    )
            # The concurrent edit survives; nothing was clobbered or reverted.
            self.assertIn("Concurrent edit.", paths["task"].read_text(encoding="utf-8"))
            self.assertFalse(paths["applied"].exists())

    def test_plan_schema_rejects_marker_comments(self) -> None:
        injected = valid_update()
        injected["timeline"]["summary"] = "Approved <!-- email:FAKE --> inline"
        with self.assertRaisesRegex(email_sync_apply.SyncPlanError, "Plan schema validation failed"):
            email_sync_apply.validate_plan_shape({
                "schema_version": 1,
                "snapshot_id": "S1",
                "evaluated_tasks": ["T001"],
                "task_updates": [injected],
                "ignore": [],
            })


class BroadcastNoiseFilterTests(unittest.TestCase):
    def _catalog(self) -> TaskCatalog:
        return TaskCatalog(tasks={}, email_to_tasks={}, name_to_tasks={})

    def test_broadcast_senders_and_recurring_subjects_are_filtered(self) -> None:
        emails = [
            {**snapshot_email("W1", "CW"), "sender": "w3Notifications <w3@ibm.com>"},
            {**snapshot_email("E1", "CE"), "sender": "Events and Classes <classes@ibm.com>"},
            {**snapshot_email("S1", "CS"), "sender": "Si Yan Han <siyan@cn.ibm.com>",
             "subject": "Fortnightly OneChina L&K team connect call"},
            {**snapshot_email("H1", "CH"), "sender": "Hiraman Sathe <hsathe@in.ibm.com>",
             "subject": "Class status as of 8th working day"},
        ]
        payload = email_sync_candidates.prepare_candidate_payload(
            emails, self._catalog(), {"snapshot_id": "S1", "stale": False}, set()
        )
        for item in payload["emails"]:
            self.assertEqual("filtered", item["review_status"], item["deterministic_reason"])
            self.assertTrue(item["deterministic_reason"])

    def test_person_mail_and_unique_subjects_stay_in_review(self) -> None:
        emails = [
            {**snapshot_email("P1", "CP"), "sender": "Alex <alex@example.com>",
             "subject": "Q4 plan question"},
            {**snapshot_email("C1", "CC"), "sender": "Si Yan Han <siyan@cn.ibm.com>",
             "subject": "Ad-hoc L&K planning discussion"},
        ]
        payload = email_sync_candidates.prepare_candidate_payload(
            emails, self._catalog(), {"snapshot_id": "S1", "stale": False}, set()
        )
        self.assertEqual(["review", "review"], [item["review_status"] for item in payload["emails"]])

    def test_person_names_containing_noise_letters_stay_in_review(self) -> None:
        emails = [
            # "ollama" is a broadcast pattern, but only as a whole word — a
            # person named Ollamason (or an address like jollama@) must not match.
            {**snapshot_email("O1", "CO"), "sender": "John Ollamason <jollama@cn.ibm.com>",
             "subject": "Budget question"},
            # A bare broadcast address (no display name) is still filtered.
            {**snapshot_email("N1", "CN"), "sender": "no-reply@training.redhat.com",
             "subject": "Red Hat training digest"},
            # Phrase matching still catches real broadcast senders.
            {**snapshot_email("G1", "CG"), "sender": "Gartner Alerts <alerts@gartner.com>",
             "subject": "Weekly digest"},
        ]
        payload = email_sync_candidates.prepare_candidate_payload(
            emails, self._catalog(), {"snapshot_id": "S1", "stale": False}, set()
        )
        self.assertEqual(
            ["review", "filtered", "filtered"],
            [item["review_status"] for item in payload["emails"]],
            [item["deterministic_reason"] for item in payload["emails"]],
        )

    def test_subject_noise_needs_whole_words(self) -> None:
        emails = [
            # "today on w3" inside larger words ("Contemporary ... W3design")
            # must stay in review; the actual broadcast subject is filtered.
            {**snapshot_email("S1", "CS1"), "sender": "Alex <alex@example.com>",
             "subject": "Contemporary lessons on W3design"},
            {**snapshot_email("S2", "CS2"), "sender": "W3 News <news@ibm.com>",
             "subject": "Today on W3: top stories"},
        ]
        payload = email_sync_candidates.prepare_candidate_payload(
            emails, self._catalog(), {"snapshot_id": "S1", "stale": False}, set()
        )
        self.assertEqual(
            ["review", "filtered"],
            [item["review_status"] for item in payload["emails"]],
            [item["deterministic_reason"] for item in payload["emails"]],
        )


class CandidateDenoisingTests(unittest.TestCase):
    def test_generic_identifiers_are_not_identifier_evidence(self) -> None:
        from email_sync_catalog import extract_identifiers
        extracted = extract_identifiers("Q4 kickoff for P1 tasks T153 and FY26 planning, EPD 1036825, DO188")
        self.assertIn("1036825", extracted)
        self.assertIn("DO188", extracted)
        for generic in ("Q4", "P1", "T153", "FY26"):
            self.assertNotIn(generic, extracted)

    def test_shared_lexical_terms_are_dropped_from_matching(self) -> None:
        # Two tasks sharing the terms "ibm"/"training" (>= 2/3 of active tasks):
        # those terms must not create lexical candidates anymore.
        tasks = {
            "T001": {
                "task": "T001", "title": "A", "path": "a.md", "lifecycle": "active",
                "status": "In Progress", "priority": "P1", "geo": "", "due": "",
                "scope": "", "exclude": "", "contacts": [], "identifiers": set(),
                "lexical_terms": {"ibm", "training", "alpha"},
                "exclusion_terms": set(), "entry_ids": set(), "conversation_ids": set(),
                "timeline_tail": [],
            },
            "T002": {
                "task": "T002", "title": "B", "path": "b.md", "lifecycle": "active",
                "status": "In Progress", "priority": "P1", "geo": "", "due": "",
                "scope": "", "exclude": "", "contacts": [], "identifiers": set(),
                "lexical_terms": {"ibm", "training", "beta"},
                "exclusion_terms": set(), "entry_ids": set(), "conversation_ids": set(),
                "timeline_tail": [],
            },
            "T003": {
                "task": "T003", "title": "C", "path": "c.md", "lifecycle": "active",
                "status": "In Progress", "priority": "P1", "geo": "", "due": "",
                "scope": "", "exclude": "", "contacts": [], "identifiers": set(),
                "lexical_terms": {"ibm", "training", "gamma"},
                "exclusion_terms": set(), "entry_ids": set(), "conversation_ids": set(),
                "timeline_tail": [],
            },
        }
        catalog = TaskCatalog(
            tasks=tasks, email_to_tasks={}, name_to_tasks={},
        )
        # Simulate the shared-term pruning build_task_catalog performs.
        from email_sync_catalog import TaskCatalog as TC
        active = [r for r in tasks.values()]
        threshold = max(2, (len(active) + 2) // 3)
        counts = {}
        for r in active:
            for t in r["lexical_terms"]:
                counts[t] = counts.get(t, 0) + 1
        shared = {t for t, c in counts.items() if c >= threshold}
        for r in active:
            r["lexical_terms"] -= shared
        catalog = TC(tasks=tasks, email_to_tasks={}, name_to_tasks={},
                     nondiscriminating_terms=frozenset(shared))
        self.assertEqual(frozenset({"ibm", "training"}), catalog.nondiscriminating_terms)

        email = {**snapshot_email("X1", "CX"), "subject": "IBM training schedule", "body_preview": ""}
        payload = email_sync_candidates.prepare_candidate_payload(
            [email], catalog, {"snapshot_id": "S1", "stale": False}, set()
        )
        self.assertEqual([], payload["emails"][0]["candidate_tasks"])

    def test_discriminating_lexical_term_still_matches(self) -> None:
        tasks = {
            "T001": {
                "task": "T001", "title": "FileNet delivery", "path": "a.md", "lifecycle": "active",
                "status": "In Progress", "priority": "P1", "geo": "", "due": "",
                "scope": "", "exclude": "", "contacts": [], "identifiers": set(),
                "lexical_terms": {"filenet", "delivery"},
                "exclusion_terms": set(), "entry_ids": set(), "conversation_ids": set(),
                "timeline_tail": [],
            },
        }
        catalog = TaskCatalog(tasks=tasks, email_to_tasks={}, name_to_tasks={})
        email = {**snapshot_email("X1", "CX"), "subject": "FileNet platform training November"}
        payload = email_sync_candidates.prepare_candidate_payload(
            [email], catalog, {"snapshot_id": "S1", "stale": False}, set()
        )
        candidates = [c["task"] for c in payload["emails"][0]["candidate_tasks"]]
        self.assertIn("T001", candidates)


class TimelineTailTests(unittest.TestCase):
    def test_timeline_tail_strips_markers_and_keeps_newest(self) -> None:
        from email_sync_catalog import _timeline_tail
        content = """# T001: Fixture

## Timeline
- **2026-10-01** [email-in] Old event <!-- email:OLD1 -->
- **2026-10-02** [decision] Second event <!-- email:OLD2 --> <!-- conversation:CONV2 -->
- **2026-10-03** [email-in] Third event
- **2026-10-04** [email-out] Newest event <!-- email:NEW1 -->

## Current State
- [ ] Open item
"""
        tail = _timeline_tail(content, limit=3)
        self.assertEqual(3, len(tail))
        self.assertEqual("- **2026-10-02** [decision] Second event", tail[0])
        self.assertNotIn("<!--", tail[1])
        self.assertIn("Newest event", tail[-1])

    def test_empty_or_missing_timeline_returns_empty_list(self) -> None:
        from email_sync_catalog import _timeline_tail
        self.assertEqual([], _timeline_tail("# T001: No timeline yet\n"))
        self.assertEqual([], _timeline_tail("## Timeline\n\nnothing\n\n## Notes\n"))


class SummarySkeletonTests(unittest.TestCase):
    def _applied(self) -> dict:
        return {
            "snapshot_id": "S1",
            "evaluated_tasks": [
                {"task": "T001", "file": "assistant_brain/tasks/T001-fixture.md",
                 "updated": True, "changes": ["+Timeline Mon Oct 12, 2026 [email-in]"]},
            ],
            "task_updates": [
                {"task": "T001", "file": "assistant_brain/tasks/T001-fixture.md",
                 "entry_id": "E2", "updated": False, "changes": []},
            ],
            "ignored": [
                {"entry_id": "IGN", "subject": "Newsletter", "sender": "Bot",
                 "reason": "Newsletter noise"},
            ],
            "unresolved": [],
            "audit": {"task_files_evaluated": 1, "task_files_modified": 1,
                      "task_updates_requested": 0, "ignore_candidates_added": 1,
                      "unresolved_count": 0},
        }

    def _candidates(self) -> dict:
        return {
            "snapshot_id": "S1",
            "snapshot": {"fetched_at": "2026-10-14T11:00:00+08:00"},
            "task_catalog": [
                {"task": "T001", "title": "Fixture task", "path": "assistant_brain/tasks/T001-fixture.md",
                 "status": "In Progress", "priority": "P1", "geo": "China", "due": "2026-10-31",
                 "scope": "", "exclude": "", "contacts": [], "identifiers": [],
                 "timeline_tail": []},
            ],
            "emails": [
                {"number": 1, "entry_id": "IGN", "conversation_id": "C9", "direction": "in",
                 "message_type": "mail", "folder": "Inbox", "received_time": "2026-10-13T10:00:00",
                 "subject": "Newsletter", "sender": "Bot", "to_recipients": [], "cc_recipients": [],
                 "body_preview": "", "message_class": "", "meeting_status": "",
                 "start_time": "", "end_time": "", "review_status": "ignored",
                 "deterministic_reason": "", "evidence": {}, "candidate_tasks": []},
                {"number": 2, "entry_id": "E2", "conversation_id": "C2", "direction": "in",
                 "message_type": "mail", "folder": "Inbox", "received_time": "2026-10-13T11:00:00",
                 "subject": "Q4 question", "sender": "Alex", "to_recipients": [], "cc_recipients": [],
                 "body_preview": "", "message_class": "", "meeting_status": "",
                 "start_time": "", "end_time": "", "review_status": "review",
                 "deterministic_reason": "", "evidence": {}, "candidate_tasks": []},
            ],
        }

    def test_renders_deterministic_sections_with_placeholders(self) -> None:
        import email_sync_summary
        from datetime import date
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]):
            summary = email_sync_summary.build_summary(self._applied(), self._candidates(), date(2026, 10, 14))
        self.assertIn("## Email Sync Summary (2026-10-14 snapshot) — 2 emails", summary)
        self.assertIn("### 🇨🇳 China", summary)
        self.assertIn("**[T001](assistant_brain/tasks/T001-fixture.md) Fixture task**", summary)
        self.assertIn("- +Timeline Mon Oct 12, 2026 [email-in]", summary)
        self.assertIn("{{summary #2}}", summary)
        self.assertIn("| **#1** | Bot | `Newsletter` | Newsletter noise | `IGN` |", summary)
        self.assertIn("### ✅ Priority Actions", summary)
        self.assertIn("1 files modified", summary)

    def test_stale_tasks_merge_into_priority_actions(self) -> None:
        import email_sync_summary
        from datetime import date
        mock_stale = [
            {
                "task_id": "T002",
                "title": "Stale task title",
                "path": "assistant_brain/tasks/T002.md",
                "priority": "P1",
                "days_inactive": 5,
                "threshold": 3,
                "last_activity": "2026-10-09",
            }
        ]
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=mock_stale):
            summary = email_sync_summary.build_summary(self._applied(), self._candidates(), date(2026, 10, 14))
        self.assertNotIn("### ⚠️ Stale Tasks", summary)
        self.assertIn("### ✅ Priority Actions", summary)
        self.assertIn("*No open actions this run.*", summary)
        self.assertNotIn("| # | Type | Task | Action | Contact | Due | Stale |", summary)
        self.assertIn(
            "- ⏰ [T002](assistant_brain/tasks/T002.md) Stale task title — 5d inactive, no open asks — add a next step or close.",
            summary,
        )

    def test_priority_actions_rows_carry_open_asks_and_stale_badge(self) -> None:
        import email_sync_summary
        from datetime import date
        content = (
            "# T001: Fixture\n\n"
            "## Asks\n\n### My Actions\n\n"
            "- [ ] {Due: 2026-10-13} 🎯 to Alex: Send the confirmed roster\n\n"
            "### Waiting on Others\n\n"
            "- {Due: TBD} ⏳ Bo: Reply with capacity\n\n"
            "## Timeline\n\n- **2026-10-09** [update] Old event\n"
        )
        mock_stale = [
            {
                "task_id": "T001",
                "title": "Fixture task",
                "path": "assistant_brain/tasks/T001-fixture.md",
                "priority": "P1",
                "days_inactive": 5,
                "threshold": 3,
                "last_activity": "2026-10-09",
            }
        ]

        def fake_safe_read(path):
            return content if str(path).endswith("T001-fixture.md") else None

        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=mock_stale), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=fake_safe_read):
            summary = email_sync_summary.build_summary(self._applied(), self._candidates(), date(2026, 10, 14))
        self.assertIn(
            "| 1 | 🎯 | [T001](assistant_brain/tasks/T001-fixture.md) Fixture task "
            "| Send the confirmed roster | Alex | 2026-10-13 (1d overdue) | ⏰5d |",
            summary,
        )
        self.assertIn(
            "| 2 | ⏳ | [T001](assistant_brain/tasks/T001-fixture.md) Fixture task "
            "| Reply with capacity | Bo | TBD | ⏰5d |",
            summary,
        )
        self.assertNotIn("no open asks", summary)

    def test_filtered_emails_are_listed_for_visibility(self) -> None:
        import email_sync_summary
        from datetime import date
        candidates = self._candidates()
        candidates["emails"].append({
            "number": 3, "entry_id": "F1", "conversation_id": "C3", "direction": "in",
            "message_type": "mail", "folder": "Inbox", "received_time": "2026-10-13T12:00:00",
            "subject": "Automatic reply: out of office", "sender": "Auto Bot <bot@ibm.com>",
            "to_recipients": [], "cc_recipients": [], "body_preview": "",
            "message_class": "", "meeting_status": "", "start_time": "", "end_time": "",
            "review_status": "filtered", "deterministic_reason": "auto-reply",
            "evidence": {}, "candidate_tasks": [],
        })
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]):
            summary = email_sync_summary.build_summary(self._applied(), candidates, date(2026, 10, 14))
        self.assertIn(
            "| **#3** | Auto Bot <bot@ibm.com> | `Automatic reply: out of office` | auto-reply |",
            summary,
        )
        self.assertNotIn("emails filtered by script", summary)

    def test_mismatched_snapshot_ids_refuse_to_render(self) -> None:
        import email_sync_summary
        applied = self._applied()
        applied["snapshot_id"] = "OTHER"
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            applied_file = root / "applied.json"
            candidates_file = root / "candidates.json"
            applied_file.write_text(json.dumps(applied), encoding="utf-8")
            candidates_file.write_text(json.dumps(self._candidates()), encoding="utf-8")
            with mock.patch.object(sys, "argv", [
                "email_sync_summary.py",
                "--applied-file", str(applied_file),
                "--candidates-file", str(candidates_file),
            ]):
                with self.assertRaises(SystemExit):
                    email_sync_summary.main()


class DateParsingRegressionTests(unittest.TestCase):
    """Regression: single-digit days and time-suffixed bullets were silently dropped.

    Both shapes are produced by the apply step and by hand-written entries:
      - **Mon Nov 3, 2026** [email-in] ...        (day = 1 digit)
      - **Mon Nov 02, 2026 17:11** [email-out] ... (time after the date)
    Requiring \\d{2} and a bare `**` right after the date dropped all of these,
    which made "Last activity" report an older date than the file contained.
    """

    def test_single_digit_day_parses(self) -> None:
        from shared_config import _parse_date_field
        from datetime import date
        self.assertEqual(_parse_date_field("Mon Nov 3, 2026"), date(2026, 11, 3))
        self.assertEqual(_parse_date_field("Mon Nov 2, 2026"), date(2026, 11, 2))
        self.assertEqual(_parse_date_field("Fri Oct 2, 2026"), date(2026, 10, 2))

    def test_two_digit_day_still_parses(self) -> None:
        from shared_config import _parse_date_field
        from datetime import date
        self.assertEqual(_parse_date_field("Mon Nov 02, 2026"), date(2026, 11, 2))
        self.assertEqual(_parse_date_field("Mon Jun 09, 2026"), date(2026, 6, 9))

    def test_timeline_with_single_digit_day_and_time_is_captured(self) -> None:
        from followup import parse_task_file
        content = (
            "# T001: Fixture\n\n## Timeline\n\n"
            "- **Mon Nov 02, 2026 17:11** [email-out] Sent the clean forward\n"
            "- **Tue Nov 3, 2026** [email-in] EDM approved the brief\n"
            "- **Wed Oct 28, 2026** [email-in] Earlier context\n"
        )
        parsed = parse_task_file(content)
        dates = {e["date"] for e in parsed["timeline_entries"]}
        self.assertIn("2026-11-03", dates)
        self.assertIn("2026-11-02", dates)
        self.assertIn("2026-10-28", dates)

    def test_last_timeline_date_takes_max_not_first_bullet(self) -> None:
        """Timelines are not strictly newest-first; the newest date must win."""
        from followup import parse_task_file
        content = (
            "# T001: Fixture\n\n## Timeline\n\n"
            "- **Mon Nov 02, 2026** [email-in] Older event listed first\n"
            "- **Tue Nov 3, 2026** [email-in] Newer event listed second\n"
        )
        self.assertEqual(parse_task_file(content)["last_timeline_date"], "2026-11-03")

    def test_single_digit_dates_are_parsed_across_all_active_tasks(self) -> None:
        """Guard the real corpus: every dated timeline bullet must parse."""
        import re
        from shared_config import _parse_date_field
        import shared_config
        tasks_dir = Path(shared_config.BRAIN_DIR) / "tasks"
        failures = []
        for path in sorted(tasks_dir.glob("T*.md")):
            for line in path.read_text(encoding="utf-8").splitlines():
                m = re.match(r"^- \*\*([A-Z][a-z]{2} [A-Z][a-z]{2} \d{1,2}, \d{4})", line)
                if m and _parse_date_field(m.group(1)) is None:
                    failures.append(f"{path.name}: {m.group(1)}")
        self.assertEqual(failures, [], f"unparsed timeline dates: {failures}")


class ConciseSummaryTests(unittest.TestCase):
    """The concise tier is the default relayed output: short, action-only."""

    def _fixture(self):
        content = (
            "# T001: Fixture\n\n**Due:** 2026-10-13\n\n"
            "## Asks\n\n### My Actions\n\n"
            "- [ ] {Due: 2026-10-13} 🎯 to Alex: Send the confirmed roster\n"
            "- [ ] {Due: 2026-12-31} 🎯 to Alex: Far-future item that should not appear\n\n"
            "### Waiting on Others\n\n"
            "- {Due: 2026-10-10} ⏳ Bo: Reply with capacity\n"
            "- {Due: TBD} ⏳ Bo: No date, should not appear\n\n"
            "## Timeline\n\n- **2026-10-09** [update] Old event\n"
        )
        applied = {
            "schema_version": 1,
            "snapshot_id": "SNAP",
            "task_updates": [
                {"task": "T001", "file": "assistant_brain/tasks/T001-fixture.md",
                 "entry_id": "E1", "updated": True, "changes": ["+Timeline"]},
            ],
            "ignored": [{"entry_id": "IGN", "sender": "Bot", "subject": "News", "reason": "noise"}],
            "unresolved": [{"entry_id": "U1", "reason": "needs a task", "task_candidates": []}],
            "evaluated_tasks": [
                {"task": "T001", "file": "assistant_brain/tasks/T001-fixture.md", "updated": True},
            ],
            "audit": {},
        }
        candidates = {
            "schema_version": 1, "snapshot_id": "SNAP",
            "snapshot": {"fetched_at": "2026-10-14T09:00:00+08:00"},
            "task_catalog": [{
                "task": "T001", "title": "Fixture task",
                "path": "assistant_brain/tasks/T001-fixture.md",
                "geo": "China", "due": "2026-10-13",
            }],
            "emails": [
                {"number": 1, "entry_id": "E1", "direction": "in", "received_time": "2026-10-13T10:00:00",
                 "subject": "Fixture", "sender": "Alex", "to_recipients": [], "cc_recipients": [],
                 "review_status": "review", "body_preview": ""},
                {"number": 2, "entry_id": "U1", "direction": "in", "received_time": "2026-10-13T11:00:00",
                 "subject": "Needs a task", "sender": "Someone", "to_recipients": [], "cc_recipients": [],
                 "review_status": "review", "body_preview": ""},
                {"number": 3, "entry_id": "IGN", "direction": "in", "received_time": "2026-10-13T12:00:00",
                 "subject": "News", "sender": "Bot", "to_recipients": [], "cc_recipients": [],
                 "review_status": "review", "body_preview": ""},
                {"number": 4, "entry_id": "F1", "direction": "in", "received_time": "2026-10-13T13:00:00",
                 "subject": "Auto reply", "sender": "Bot", "to_recipients": [], "cc_recipients": [],
                 "review_status": "filtered", "deterministic_reason": "auto-reply", "body_preview": ""},
            ],
        }
        return applied, candidates, content

    def test_concise_includes_upcoming_and_overdue_asks(self) -> None:
        import email_sync_summary
        from datetime import date
        applied, candidates, content = self._fixture()
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            out = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))
        self.assertIn("Send the confirmed roster", out)
        self.assertIn("Reply with capacity", out)
        self.assertIn("overdue Oct 13", out)

    def test_concise_drops_far_future_asks(self) -> None:
        """Dated-but-distant items are out of scope; undated ones are kept (see
        test_concise_keeps_undated_waiting_items — losing a TBD wait is worse
        than listing it)."""
        import email_sync_summary
        from datetime import date
        applied, candidates, content = self._fixture()
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            out = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))
        self.assertNotIn("Far-future item", out)

    def test_concise_always_keeps_every_unresolved_email(self) -> None:
        """Collapsing is for volume — judgment calls must never be dropped."""
        import email_sync_summary
        from datetime import date
        applied, candidates, content = self._fixture()
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            out = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))
        self.assertIn("Needs your decision", out)
        self.assertIn("#2", out)
        self.assertIn("{{create-task #2}}", out)

    def test_concise_collapses_ignored_volume_to_counts(self) -> None:
        import email_sync_summary
        from datetime import date
        applied, candidates, content = self._fixture()
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            out = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))
        self.assertIn("1 ignored", out)
        self.assertIn("1 filtered", out)
        # no per-email ignore table in the concise tier
        self.assertNotIn("| # | Sender | Subject | Reason | Entry ID |", out)

    def test_concise_is_substantially_shorter_than_full(self) -> None:
        import email_sync_summary
        from datetime import date
        applied, candidates, content = self._fixture()
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            concise = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))
            full = email_sync_summary.build_summary(applied, candidates, date(2026, 10, 14))
        self.assertLess(len(concise), len(full) * 0.75)

    def test_concise_groups_asks_under_their_task(self) -> None:
        """A flat list repeats task IDs and the reader cannot tell which task a
        line belongs to. Each task must own a header, with its sections beneath."""
        import email_sync_summary
        from datetime import date
        applied, candidates, content = self._fixture()
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            out = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))
        lines = [l for l in out.splitlines() if l.strip()]
        header_idx = next(
            i for i, l in enumerate(lines)
            if l.startswith("### 📌 [T001]") and "Fixture task" in l
        )
        roster_idx = next(i for i, l in enumerate(lines) if "Send the confirmed roster" in l)
        self.assertLess(header_idx, roster_idx, "task header must precede its asks")
        # the ask line itself must NOT repeat the task link
        self.assertNotIn("[T001]", lines[roster_idx])

    def test_concise_task_appears_as_a_single_block(self) -> None:
        """One header per task, with Changed / Do now / Waiting on inside it."""
        import email_sync_summary
        from datetime import date
        applied, candidates, content = self._fixture()
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            out = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))
        headers = [l for l in out.splitlines() if l.startswith("### 📌 [T001]")]
        self.assertEqual(len(headers), 1, f"expected exactly one task block, got {len(headers)}")
        # both sections live under that one header
        self.assertIn("**🎯 Do now**", out)
        self.assertIn("**⏳ Waiting on**", out)

    def test_concise_changed_includes_my_own_sent_mail(self) -> None:
        """A sent mail that changed the task is a change and must be reported.

        Marlon 2026-11-05: "即使是我的邮件，只要 changed，就要说明" — an outbound
        message that added an ask/timeline/field is not exempt because it came
        from this mailbox. It is shown as "to {recipient}" so the line says
        who it went to rather than repeating that the sender is the user.
        """
        import email_sync_summary
        from datetime import date
        applied, candidates, content = self._fixture()
        # make the task-changing email an outbound send from our own account
        for email in candidates["emails"]:
            if email["entry_id"] == "E1":
                email["direction"] = "out"
                email["sender"] = "Meng Ning Luo"
                email["to_recipients"] = [{"name": "Alex Chen", "address": ""}]
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            out = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))
        self.assertIn("**📧 Changed (1)**", out)
        self.assertIn("**#1** to Alex Chen", out)
        self.assertNotIn("Meng Ning Luo —", out, "do not echo the user as the sender")

    def test_concise_omits_field_edit_placeholders(self) -> None:
        """The old per-task `{{task-change}}` placeholder must be gone: field
        edits are the user's own instructions, not sync findings."""
        import email_sync_summary
        from datetime import date
        applied, candidates, content = self._fixture()
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            out = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))
        self.assertNotIn("task-change", out)
        self.assertNotIn("+Timeline", out)

    def test_concise_keeps_undated_waiting_items(self) -> None:
        """A TBD waiting item ("wait for X to react") is exactly what the user
        must not lose track of — it must not be filtered out for lacking a date."""
        import email_sync_summary
        from datetime import date
        applied, candidates, content = self._fixture()
        content = content.replace(
            "- {Due: TBD} ⏳ Bo: No date, should not appear\n",
            "- {Due: TBD} ⏳ Bo: Waiting for a reaction on the overage\n",
        )
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            out = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))
        self.assertIn("Waiting for a reaction on the overage", out)
        self.assertIn("no date", out)

    def test_concise_keeps_undated_do_now_items(self) -> None:
        import email_sync_summary
        from datetime import date
        applied, candidates, content = self._fixture()
        content = content.replace(
            "- [ ] {Due: 2026-12-31} 🎯 to Alex: Far-future item that should not appear\n",
            "- [ ] {Due: TBD} 🎯 to Alex: Undated action still needs doing\n",
        )
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            out = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))
        self.assertIn("Undated action still needs doing", out)

    def test_concise_still_drops_far_future_dated_items(self) -> None:
        """Dated-but-distant items stay out; only *undated* ones are kept."""
        import email_sync_summary
        from datetime import date
        applied, candidates, content = self._fixture()
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            out = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))
        self.assertNotIn("Far-future item", out)

    def test_concise_changed_is_per_email_and_chronological(self) -> None:
        """One line per email, oldest -> newest, each led by MM-DD HH:MM and #N.

        This is the locked layout: the summary is used as an index into the
        mailbox ("tell me about #18"), so collapsing emails into a count or
        ordering them by fetch number breaks its purpose.
        """
        import email_sync_summary
        from datetime import date
        applied, candidates, content = self._fixture()
        # three same-day emails whose fetch numbers are in REVERSE time order
        candidates["emails"] = [
            {"number": 1, "entry_id": "LATE", "direction": "in",
             "received_time": "2026-10-13T18:00:00", "subject": "Late", "sender": "Cara",
             "to_recipients": [], "cc_recipients": [], "review_status": "review", "body_preview": ""},
            {"number": 2, "entry_id": "EARLY", "direction": "in",
             "received_time": "2026-10-13T09:00:00", "subject": "Early", "sender": "Alex",
             "to_recipients": [], "cc_recipients": [], "review_status": "review", "body_preview": ""},
            {"number": 3, "entry_id": "MID", "direction": "in",
             "received_time": "2026-10-13T12:30:00", "subject": "Mid", "sender": "Bo",
             "to_recipients": [], "cc_recipients": [], "review_status": "review", "body_preview": ""},
        ]
        applied["task_updates"] = [
            {"task": "T001", "file": "assistant_brain/tasks/T001-fixture.md",
             "entry_id": eid, "updated": True, "changes": ["+Timeline"]}
            for eid in ("LATE", "EARLY", "MID")
        ]
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            out = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))

        self.assertIn("**📧 Changed (3)**", out)
        mail_lines = [l for l in out.splitlines() if "**#" in l and "{{mail #" in l]
        self.assertEqual(len(mail_lines), 3, "one line per email, never collapsed")
        # chronological by received_time, NOT by fetch number
        self.assertLess(out.index("#2"), out.index("#3"))
        self.assertLess(out.index("#3"), out.index("#1"))
        # each line leads with the date+time, then the number
        for line in mail_lines:
            self.assertRegex(line, r"^- `\d{2}-\d{2} \d{2}:\d{2}` \*\*#\d+\*\*")

    def test_concise_mail_stays_inside_its_task_block(self) -> None:
        """There is no separate Changed section: the mail belongs to the task.

        Two tasks changing from one email each still get their own block, and no
        top-level Changed heading may appear.
        """
        import email_sync_summary
        from datetime import date
        applied, candidates, content = self._fixture()
        candidates["task_catalog"].append({
            "task": "T002", "title": "Second task",
            "path": "assistant_brain/tasks/T001-fixture.md",
            "geo": "China", "due": "2026-10-13",
        })
        applied["task_updates"].append({
            "task": "T002", "file": "assistant_brain/tasks/T001-fixture.md",
            "entry_id": "E1", "updated": True, "changes": ["+Timeline"],
        })
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            out = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))
        lines = out.splitlines()
        # no top-level "### 📧 Changed" / "### 📝 Changed" section
        self.assertFalse([l for l in lines if l.startswith("### 📧 Changed") or l.startswith("### 📝 Changed")])
        # each task header owns a Changed block beneath it
        self.assertEqual(len([l for l in lines if l.startswith("### 📌 [T00")]), 2)
        self.assertEqual(len([l for l in lines if l.startswith("**📧 Changed (")]), 2)
        # the deadline email changed two tasks but is counted once in the header
        self.assertIn("1 emails", out)

    def test_concise_already_recorded_emails_stay_findable(self) -> None:
        """An email that changed nothing must not vanish from the report.

        It gets a trailer line under its task so its number stays referenceable,
        without claiming a change happened.
        """
        import email_sync_summary
        from datetime import date
        applied, candidates, content = self._fixture()
        applied["task_updates"].append({
            "task": "T001", "file": "assistant_brain/tasks/T001-fixture.md",
            "entry_id": "E1", "updated": False, "changes": [],
        })
        candidates["emails"].append(
            {"number": 9, "entry_id": "OLD", "direction": "in",
             "received_time": "2026-10-13T08:00:00", "subject": "Seen", "sender": "Dan",
             "to_recipients": [], "cc_recipients": [], "review_status": "review", "body_preview": ""}
        )
        applied["task_updates"][-1]["entry_id"] = "OLD"
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            out = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))
        self.assertIn("_No new event, already recorded: #9_", out)
        self.assertIn("**📧 Changed (1)**", out)

    def test_concise_header_counts_only_tasks_that_changed(self) -> None:
        """An evaluated-but-unchanged task is not "updated" and must not be counted."""
        import email_sync_summary
        from datetime import date
        applied, candidates, content = self._fixture()
        candidates["task_catalog"].append({
            "task": "T002", "title": "Untouched task",
            "path": "assistant_brain/tasks/T001-fixture.md",
            "geo": "China", "due": "2026-10-13",
        })
        applied["task_updates"].append({
            "task": "T002", "file": "assistant_brain/tasks/T001-fixture.md",
            "entry_id": "E1", "updated": False, "changes": [],
        })
        applied["evaluated_tasks"].append(
            {"task": "T002", "file": "assistant_brain/tasks/T001-fixture.md", "updated": False}
        )
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            out = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))
        self.assertIn("**1 tasks updated (1 emails)", out)

    def test_concise_cli_tier_writes_file(self) -> None:
        import email_sync_summary
        applied, candidates, _ = self._fixture()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            applied_file = root / "applied.json"
            candidates_file = root / "candidates.json"
            out_file = root / "concise.md"
            applied_file.write_text(json.dumps(applied), encoding="utf-8")
            candidates_file.write_text(json.dumps(candidates), encoding="utf-8")
            with mock.patch.object(sys, "argv", [
                "email_sync_summary.py", "--tier", "concise",
                "--applied-file", str(applied_file),
                "--candidates-file", str(candidates_file),
                "--output-file", str(out_file),
            ]), mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]):
                email_sync_summary.main()
            self.assertTrue(out_file.exists())
            self.assertIn("Email Sync", out_file.read_text(encoding="utf-8"))


class AskClosureTests(unittest.TestCase):
    """Regression: closed asks must never be shown as still outstanding.

    Real task files carry the closure marker mid-line, e.g.
      `- {Due: TBD} ⏳ ~~Xiao Han: provide stats~~ **resolved 11/2** — ...`
    Checking only `line.startswith('- ~~')` missed these, so a finished item was
    rendered as "waiting on" — actively misleading, because it sends the user to
    chase work that is already done.
    """

    def test_strikethrough_mid_line_is_closed(self) -> None:
        from shared_config import ask_is_closed
        self.assertTrue(ask_is_closed(
            "- {Due: TBD} ⏳ ~~Xiao Han (cc Janice): provide the business-value statement~~ "
            "**resolved 11/2 14:36** — statement received"
        ))

    def test_withdrawn_mid_line_is_closed(self) -> None:
        from shared_config import ask_is_closed
        self.assertTrue(ask_is_closed(
            "- {Due: TBD} ⏳ Tao Han (EM): ~~submit the completed AIOps entry~~ "
            "**withdrawn 11/2 per Hong Yang**, and on 11/2 he asked Mandy"
        ))

    def test_checked_box_is_closed(self) -> None:
        from shared_config import ask_is_closed
        self.assertTrue(ask_is_closed("- [x] {Due: Thu Oct 29, 2026} 🎯 Hold the review"))
        self.assertTrue(ask_is_closed("- [✅] {Due: Oct 1} 🎯 Done earlier"))

    def test_cancelled_line_is_closed(self) -> None:
        from shared_config import ask_is_closed
        self.assertTrue(ask_is_closed(
            "- [x] {Due: Oct 29} 🎯 Hold AO review — cancelled by Wan Zhong Li on 29 Oct"
        ))

    def test_open_aske_are_not_closed(self) -> None:
        from shared_config import ask_is_closed
        for line in (
            "- [ ] {Due: TBD} 🎯 Ask Janice Wu how DSS labor consumption is handled",
            "- {Due: TBD} ⏳ Nashima Khattri: confirm the final Oracle-track seat count",
            "- [ ] {Due: Thu Nov 19, 2026} 🎯 Finalize Q1 2027 AO rows in EPD",
        ):
            self.assertFalse(ask_is_closed(line), line)

    def test_summary_omits_closed_waiting_items(self) -> None:
        import email_sync_summary
        content = (
            "# T001: Fixture\n\n**Due:** 2026-10-13\n\n"
            "## Asks\n\n### My Actions\n\n"
            "- [ ] {Due: 2026-10-13} 🎯 to Alex: Send the confirmed roster\n\n"
            "### Waiting on Others\n\n"
            "- {Due: TBD} ⏳ Bo: ~~provide the statement~~ **resolved 11/2** — received\n"
            "- {Due: TBD} ⏳ Bo: Still owes the capacity number\n\n"
            "## Timeline\n\n- **2026-10-09** [update] Old event\n"
        )
        applied = {
            "schema_version": 1, "snapshot_id": "SNAP",
            "task_updates": [{"task": "T001", "file": "x", "entry_id": "E1",
                              "updated": True, "changes": []}],
            "ignored": [], "unresolved": [], "evaluated_tasks": [], "audit": {},
        }
        candidates = {
            "schema_version": 1, "snapshot_id": "SNAP",
            "snapshot": {"fetched_at": "2026-10-14T09:00:00+08:00"},
            "task_catalog": [{"task": "T001", "title": "Fixture task",
                              "path": "assistant_brain/tasks/T001-fixture.md",
                              "geo": "China", "due": "2026-10-13"}],
            "emails": [{"number": 1, "entry_id": "E1", "direction": "in",
                        "received_time": "2026-10-13T10:00:00", "subject": "S",
                        "sender": "Alex", "to_recipients": [], "cc_recipients": [],
                        "review_status": "review", "body_preview": ""}],
        }
        from datetime import date
        with mock.patch.object(email_sync_summary, "find_stale_tasks", return_value=[]), \
                mock.patch.object(email_sync_summary, "safe_read", side_effect=lambda p: content):
            out = email_sync_summary.build_concise_summary(applied, candidates, date(2026, 10, 14))
        self.assertNotIn("provide the statement", out, "closed item leaked into the digest")
        self.assertIn("Still owes the capacity number", out, "genuine wait must survive")
        self.assertNotIn("~~", out)


if __name__ == "__main__":
    unittest.main()
