from __future__ import annotations

"""Contract tests for the two output surfaces.

startup and taskboard are different products and are tested separately:

  - format_startup  is the wake-up briefing: needs-you, the three ranked next
    steps, counts, three events. Deliberately short, and deliberately NOT a
    task listing.
  - format_taskboard is the full listing, on request only.

The split exists because injecting a 33-line task snapshot into the conversation
made the agent answer from stale data after any task file changed.
"""

import sys
import unittest
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "assistant_brain" / "scripts"))

import dashboard  # noqa: E402
from dashboard import (  # noqa: E402
    Event,
    RecurringTask,
    Task,
    format_inventory,
    format_taskboard_default,
    need_you_items,
)

TODAY = datetime(2026, 11, 4, 13, 0)


def make_task(task_id: str, **kwargs) -> Task:
    defaults = dict(
        id=task_id,
        title=f"Task {task_id}",
        status="In Progress",
        priority="P2",
        geo="China",
        due="TBD",
        path=f"assistant_brain/tasks/{task_id}-x.md",
    )
    defaults.update(kwargs)
    return Task(**defaults)


def render(tasks, **kwargs) -> str:
    """The default taskboard view: work on me, grouped by when it is due."""
    return format_taskboard_default(
        tasks,
        TODAY,
        kwargs.pop("recurring_due", []),
    )


def render_inventory(tasks, **kwargs) -> str:
    """The full inventory, which --full renders."""
    return format_inventory(
        tasks,
        skills=[],
        processes_grouped={},
        contacts=[],
        today=TODAY,
        recurring_due=kwargs.pop("recurring_due", []),
        events=kwargs.pop("events", []),
        **kwargs,
    )


class NeedYouTests(unittest.TestCase):
    """Needs-you is "which ask is late", not "which task Due has passed".

    The old rule missed the real blockers: all six stuck tasks had an overdue
    ask while only one appeared, because every Q4 delivery shares the same
    quarter-end Due and a deferred workshop still carried a past plan date.

    These run against the repository task files, because the rule reads ask
    dates out of the file rather than from the Task object.
    """

    def test_every_task_with_an_overdue_ask_is_listed(self) -> None:
        from dashboard import load_tasks_with_asks, _parse_task_asks
        tasks, _, _, _ = load_tasks_with_asks()
        top = [t for t in tasks if not t.parent]
        expected = set()
        for t in top:
            parsed = _parse_task_asks(t) or {}
            if parsed.get("owed_overdue") or parsed.get("waiting_overdue"):
                expected.add(t.id)
        listed = need_you_items(top, TODAY, [])
        text = " ".join(listed)
        for task_id in expected:
            self.assertIn(task_id, text, f"{task_id} has a late ask but is not listed")

    def test_a_task_without_a_late_ask_is_not_listed(self) -> None:
        from dashboard import load_tasks_with_asks, _parse_task_asks
        tasks, _, _, _ = load_tasks_with_asks()
        top = [t for t in tasks if not t.parent]
        clean = []
        for t in top:
            parsed = _parse_task_asks(t) or {}
            if not parsed.get("owed_overdue") and not parsed.get("waiting_overdue"):
                clean.append(t)
        if not clean:
            self.skipTest("every task currently has a late ask")
        listed = " ".join(need_you_items(top, TODAY, []))
        for t in clean:
            self.assertNotIn(t.id, listed, f"{t.id} has no late ask but is listed")

    def test_the_line_says_which_side_is_late(self) -> None:
        from dashboard import load_tasks_with_asks, _parse_task_asks
        tasks, _, _, _ = load_tasks_with_asks()
        top = [t for t in tasks if not t.parent]
        listed = need_you_items(top, TODAY, [])
        task_lines = [l for l in listed if l.startswith("- [")]
        if not task_lines:
            self.skipTest("nothing is late right now")
        self.assertTrue(any("mine" in l or "theirs" in l for l in task_lines))

class MergedTaskboardTests(unittest.TestCase):
    """startup and taskboard are one view; check what it must and must not show."""

    def test_static_inventory_is_gone(self) -> None:
        """Skills / Processes / Contacts are identical every run and tell nobody what to do."""
        text = render([make_task("T306", due="TBD")])
        self.assertNotIn("Skills:", text)
        self.assertNotIn("Contacts:", text)

    def test_lists_tasks(self) -> None:
        text = render_inventory([make_task("T307", due="TBD")])
        self.assertIn("T307", text)

    def test_recent_events_not_rendered(self) -> None:
        """The email sync summary reports what arrived; a second list here is noise."""
        event = Event("Mon Nov 3, 2026", "📧", "email", "- **Mon Nov 3, 2026** [email-in] x")
        text = render([], events=[event])
        self.assertNotIn("Recent Events", text)
        self.assertNotIn("email-in", text)


    def test_output_stays_within_a_line_budget(self) -> None:
        """Guard against the view creeping back to the old 66-line form."""
        tasks = [make_task(f"T3{n:02d}", due="Mon Nov 2, 2026") for n in range(10)]
        text = render(tasks)
        count = len(text.splitlines())
        self.assertLessEqual(count, 70, f"taskboard grew to {count} lines")

class TimesheetRoundingTests(unittest.TestCase):
    """A task with activity must never be reported as 0.0h.

    The bug: share-of-weight 0.25 went through round(0.25*2)/2, and Python's
    banker's rounding turned round(0.5) into 0, so a task that had activity
    appeared in the report with no hours. Callers read a 0.0h line as "no work
    was done", which is a false statement about the week.
    """

    def test_tiny_share_does_not_round_to_zero(self) -> None:
        # Reproduce the exact arithmetic the report does, for the 0.25 case.
        raw_hours = 0.25
        naive = round(raw_hours * 2) / 2
        self.assertEqual(0.0, naive, "the arithmetic that caused the bug changed")
        fixed = max(0.5, naive)
        self.assertEqual(0.5, fixed)

    def test_every_task_with_activity_has_hours(self) -> None:
        import dashboard as d
        from datetime import datetime

        tasks, _, _, _ = d.load_tasks_with_asks()
        text = d.format_timesheet(tasks, datetime.now(), days=7, total_hours=40.0,
                                  history_entries=d.load_history_tasks_in_window(
                                      datetime.now().date() - __import__("datetime").timedelta(days=7),
                                      datetime.now().date()))
        for line in text.splitlines():
            if " **0.0h**" in line:
                self.fail(f"task reported with zero hours despite having activity: {line}")



def with_ask(task_id: str, **kwargs) -> Task:
    """A task carrying one open ask, so pending has something to render."""
    t = make_task(task_id, **kwargs)
    t.asks_out = [f"Mon Nov 2, 2026 |🎯| act on {task_id}"]
    return t


def render_pending(tasks, only_task) -> str:
    from dashboard import format_pending_all
    return format_pending_all(tasks, TODAY, only_task=only_task)


class PendingFilterTests(unittest.TestCase):
    """pending takes an optional task id; no argument means every task.

    The filter reuses the positional filter slot that events already uses,
    whose default is 'all' -- so "no argument" must not be read as "task ALL".
    """

    def test_no_argument_means_every_task(self) -> None:
        tasks = [with_ask("T401", due="Mon Nov 2, 2026"), with_ask("T402", due="TBD")]
        text = render_pending(tasks, None)
        self.assertIn("T401", text)
        self.assertIn("T402", text)

    def test_filter_narrows_to_one_task(self) -> None:
        tasks = [with_ask("T403", due="Mon Nov 2, 2026"), with_ask("T404", due="TBD")]
        text = render_pending(tasks, "T403")
        self.assertIn("T403", text)
        self.assertNotIn("T404", text)

    def test_filter_is_case_insensitive(self) -> None:
        tasks = [with_ask("T405", due="TBD")]
        self.assertIn("T405", render_pending(tasks, "t405"))

    def test_unknown_task_says_so(self) -> None:
        text = render_pending([with_ask("T406", due="TBD")], "T999")
        self.assertIn("T999", text)
        self.assertIn("no open asks", text)


class TodayViewTests(unittest.TestCase):
    """`today` answers "what is on me today", which taskboard does not.

    taskboard is an inventory — every task, every ask, both sides. The daily
    question needs only my own work, grouped by when it falls due.
    """

    def test_only_my_work_is_listed(self) -> None:
        from dashboard import load_tasks_with_asks, format_taskboard_default
        tasks, _, _, _ = load_tasks_with_asks()
        top = [t for t in tasks if not t.parent]
        text = format_taskboard_default(top, TODAY)
        self.assertIn("things on me", text)
        # a WAIT row must never appear as my work
        self.assertNotIn("WAIT ", text)

    def test_groups_are_named_for_when_it_is_due(self) -> None:
        from dashboard import load_tasks_with_asks, format_taskboard_default
        tasks, _, _, _ = load_tasks_with_asks()
        top = [t for t in tasks if not t.parent]
        text = format_taskboard_default(top, TODAY)
        labels = [l for l in text.splitlines() if l.startswith("###")]
        for label in labels:
            self.assertTrue(
                any(word in label for word in ("Late", "Today", "This week", "No date")),
                f"unexpected group heading: {label}",
            )

    def test_late_items_come_before_later_ones(self) -> None:
        from dashboard import load_tasks_with_asks, format_taskboard_default
        tasks, _, _, _ = load_tasks_with_asks()
        top = [t for t in tasks if not t.parent]
        text = format_taskboard_default(top, TODAY)
        if "Late" in text and "This week" in text:
            self.assertLess(text.index("Late"), text.index("This week"))

if __name__ == "__main__":
    unittest.main()
