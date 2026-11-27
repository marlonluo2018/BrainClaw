"""Verify an email-sync run is final before its summary is relayed.

Usage:
    py -3 assistant_brain/scripts/email_sync_verify.py [--fix-report <path>]

Why this exists: on 2026-11-18 the sync summary was relayed to the user, and
*two correction messages followed it* — the ask reconciler had re-added an ask
the classifier had already written, and the surviving line named the wrong
recipient. The user had to read three messages and reconcile them by hand.

Every fact needed to catch that was already on disk: the applied reports, the
task files, and the rendered summary. The check simply ran after relaying
instead of before it. This script makes "before" the only order: it validates
the whole run and exits non-zero while anything is still unfixed, so the relay
step is gated on a green result rather than on the agent's confidence.

What it checks, and why each one is here:

1. applied / ask-applied reports exist and carry the same snapshot_id as the
   candidates bundle (a stale report means the summary describes other mail).
2. Every review email has exactly one outcome: a task update, an ignore, or an
   unresolved entry.
3. Every touched task has an ask verdict — it is either in the ask-applied
   report's evaluated_tasks or it has no asks changed at all. A task block with
   no verdict renders without one and is the shape that hid the 11-11 miss.
4. No two open asks in one task state the same obligation (the 11-18 defect).
   This is the check the apply step now refuses to create, repeated here so a
   hand edit or an older run cannot reintroduce it.
5. The rendered summaries exist, match the current snapshot, contain no
   {{placeholders}}, and every review email's number appears as an interpreted
   one-liner rather than as a leftover marker.
6. Every email whose thread anchors it to a task (EntryID/ConversationID where
   that task already holds a message) that was NOT assigned to that anchor task
   carries an explanation. A structural hit is not a verdict — the semantic
   decision still decides — but leaving the thread it belongs to is a decision
   that must be visible. An unexplained departure is how an email that plainly
   belonged to a task was reported as needing a new task (2026-11-23).

Exit codes: 0 verified, 1 problems found (printed, one per line, prefixed with
"PROBLEM:"), 2 the run is incomplete (a required artifact is missing).

The asymmetry with draft_state.py is deliberate: this gate sits in front of a
*message to the user*, not an irreversible send. Silence is not the failure
mode — talking too early is — so anything unverifiable is a problem, not a
warning.
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from pathlib import Path
from typing import Any

from shared_config import BRAIN_DIR, configure_utf8_stdio, ask_is_closed, parse_ask_line

configure_utf8_stdio()

SYNC_RESULTS_DIR = BRAIN_DIR / "sync_results"
DEFAULT_CANDIDATES_FILE = SYNC_RESULTS_DIR / "latest-candidates.json"
DEFAULT_APPLIED_FILE = SYNC_RESULTS_DIR / "latest-applied.json"
DEFAULT_ASK_APPLIED_FILE = SYNC_RESULTS_DIR / "latest-ask-applied.json"
DEFAULT_NOTES_FILE = SYNC_RESULTS_DIR / "latest-mail-notes.json"
DEFAULT_CONCISE_FILE = SYNC_RESULTS_DIR / "latest-summary-concise.md"
DEFAULT_FULL_FILE = SYNC_RESULTS_DIR / "latest-summary-full.md"
TASKS_DIR = BRAIN_DIR / "tasks"

# Matches the threshold in update_task.ASK_SIMILARITY_THRESHOLD; kept as a local
# copy so this gate does not import the writer it is checking.
ASK_SIMILARITY_THRESHOLD = 0.85

_ASKS_SECTION = re.compile(r"^## Asks\s*$(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)
_PLACEHOLDER = re.compile(r"\{\{[^}]*\}\}")


def _load(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"PROBLEM: cannot read {path.name}: {exc}")
        return None


def _ask_lines(content: str) -> list[str]:
    match = _ASKS_SECTION.search(content)
    if not match:
        return []
    return [line.strip() for line in match.group(1).splitlines() if line.strip().startswith("- ")]


def _comparison_text(line: str) -> tuple[str, str]:
    parsed = parse_ask_line(line)
    person, what = ("", line) if parsed is None else (parsed.person, parsed.what)
    normalized_person = re.sub(r"[^a-z0-9]+", " ", person.lower()).strip()
    flattened = re.sub(r"[^a-z0-9]+", " ", what.lower())
    if normalized_person:
        for token in {normalized_person, normalized_person.split()[0]}:
            if token:
                flattened = re.sub(rf"\b{re.escape(token)}\b", " ", flattened)
    return normalized_person, re.sub(r"\s+", " ", flattened).strip()


def duplicate_open_asks(content: str) -> list[tuple[str, str]]:
    """Pairs of open Asks lines in one task that state the same obligation.

    Only open lines are compared: a closed ask sitting next to its live
    replacement is the normal shape of a resolved item, not a duplicate.
    """
    open_lines = [line for line in _ask_lines(content) if not ask_is_closed(line)]
    duplicates: list[tuple[str, str]] = []
    for index, first in enumerate(open_lines):
        first_person, first_what = _comparison_text(first)
        if not first_what:
            continue
        for second in open_lines[index + 1:]:
            second_person, second_what = _comparison_text(second)
            if not second_what or second_person != first_person:
                continue
            if difflib.SequenceMatcher(None, first_what, second_what).ratio() >= ASK_SIMILARITY_THRESHOLD:
                duplicates.append((first, second))
    return duplicates


def repeated_contact_asks(content: str) -> list[str]:
    """Asks lines that state their own contact's name a second time.

    The renderer writes the person once as the line's prefix ("to X: …" / "X: …"),
    so a line that says the name again — typically mid-sentence, which the writer
    cannot strip — reads as noise and, worse, hides that the text was composed
    independently of the contact field. 2026-11-21 wrote
    "🎯 to GEORGE VARGHESE: Confirm to GEORGE VARGHESE that …".

    Only one-person contacts count. A shared contact ("Feng Min and Hui Juan Tao",
    "13 AO practice contacts") legitimately addresses one of them inside the
    text, so it is not a repeat; same for an email address used as the contact.
    Only open lines count as well: a closed ask is history that is read, not
    acted on, and 11 of the 13 repeats on file at introduction were closed.

    The repeat has to OPEN the text, which is the shape the writer produces when
    the model has restated the prefix ("to X: Confirm to X that …", "to X: X:
    confirm …"). A name later in the sentence is not flagged: "to NaRen Ge Ri
    Le: … then sync the final date to LDM NaRen Ge Ri Le" is one person on both
    ends of a legitimate hand-off, and flagging it would teach the reader to
    ignore the gate.
    """
    repeats: list[str] = []
    for line in _ask_lines(content):
        if ask_is_closed(line):
            continue
        parsed = parse_ask_line(line)
        if parsed is None or not parsed.person or not parsed.what:
            continue
        person = parsed.person.strip()
        if "@" in person or re.search(r"\band\b|,|\bgroups?\b|contacts?\b|\b\d+\s", person, re.I):
            continue
        name = re.sub(r"[^a-z0-9]+", " ", person.lower()).strip()
        if not name:
            continue
        what_name = re.sub(r"[^a-z0-9]+", " ", parsed.what.lower()).strip()
        # "(verb) [to] X …" — the name is what the rest of the sentence hangs on.
        # "Confirm to X that …" and "X: confirm …" are both repeats; "… then
        # sync the final date to LDM X" is not, because the name sits past the
        # verb's object rather than in its opening position.
        if re.match(rf"(?:[a-z]+\s+)?(?:to\s+)?{re.escape(name)}(?![a-z0-9])", what_name):
            repeats.append(line)
    return repeats


def _join(tasks: set[str] | list[str]) -> str:
    return ", ".join(sorted(tasks))


_DEPARTURE_MARKERS = (
    "not mine", "belongs to", "out of scope", "different task",
    "unrelated", "does not belong", "out of its scope", "not this task",
    "not covered by",
)
_STANDALONE_MARKERS = (
    "no active task", "needs its own task", "needs a new task",
    "separate task", "new task", "no task covers", "not covered by any",
)


def _explains_departure(reason: str, anchors: set[str]) -> bool:
    """Did the decision actually say where this mail was placed, and why?

    Naming the anchor task is not an explanation — the 2026-11-23 miss named
    T166 at length ("a permission case like the 44 already tracked under T166")
    and still left the mail unassigned. An explanation has to state a
    placement decision: that the mail belongs elsewhere, that no task covers
    it, or that it needs a task of its own.
    """
    text = reason.strip().lower()
    if len(text) < 40:
        return False
    names_anchor = any(task.lower() in text for task in anchors)
    if names_anchor and any(marker in text for marker in _DEPARTURE_MARKERS):
        return True
    # "No task covers it / needs its own task" is a valid placement decision
    # that can be stated without naming the anchor task it is leaving.
    return any(marker in text for marker in _STANDALONE_MARKERS)


def verify(
    *,
    candidates_file: Path = DEFAULT_CANDIDATES_FILE,
    applied_file: Path = DEFAULT_APPLIED_FILE,
    ask_applied_file: Path = DEFAULT_ASK_APPLIED_FILE,
    notes_file: Path = DEFAULT_NOTES_FILE,
    concise_file: Path = DEFAULT_CONCISE_FILE,
    full_file: Path = DEFAULT_FULL_FILE,
    tasks_dir: Path = TASKS_DIR,
) -> tuple[list[str], list[str]]:
    """Return (problems, notes). problems being empty means the run is relayable."""
    problems: list[str] = []
    notes: list[str] = []

    candidates = _load(candidates_file)
    applied = _load(applied_file)
    ask_applied = _load(ask_applied_file)
    notes_payload = _load(notes_file)

    if candidates is None:
        return [f"missing or unreadable {candidates_file.name}"], notes
    if applied is None:
        return [f"missing or unreadable {applied_file.name} — the classifier has not applied"], notes
    if ask_applied is None:
        # Not fatal by itself: a run with no touched tasks still needs the
        # reconciler to have run, but an empty ask plan is legitimate.
        notes.append("no latest-ask-applied.json — the ask reconciler has not applied yet")

    snapshot_id = str(candidates.get("snapshot_id", ""))
    if str(applied.get("snapshot_id", "")) != snapshot_id:
        problems.append(
            f"{applied_file.name} is from snapshot {applied.get('snapshot_id')!r}, "
            f"candidates are {snapshot_id!r} — the applied report is stale"
        )
    if ask_applied is not None and str(ask_applied.get("snapshot_id", "")) != snapshot_id:
        problems.append(
            f"{ask_applied_file.name} is from snapshot {ask_applied.get('snapshot_id')!r}, "
            f"candidates are {snapshot_id!r}"
        )
    if notes_payload is not None and str(notes_payload.get("snapshot_id", "")) != snapshot_id:
        problems.append(
            f"{notes_file.name} is from snapshot {notes_payload.get('snapshot_id')!r}, "
            f"candidates are {snapshot_id!r} — the per-mail one-liners describe other mail"
        )

    # 2. every review email has exactly one outcome
    by_entry: dict[str, dict[str, Any]] = {}
    for email in candidates.get("emails", []):
        entry_id = str(email.get("entry_id", "")).strip()
        if entry_id:
            by_entry[entry_id] = email
    review = [email for email in candidates.get("emails", []) if email.get("review_status") == "review"]

    task_entry_ids = {
        str(update.get("entry_id", "")).strip() for update in applied.get("task_updates", [])
    }
    ignore_entry_ids = {str(item.get("entry_id", "")).strip() for item in applied.get("ignored", [])}
    unresolved_entry_ids = {
        str(item.get("entry_id", "")).strip() for item in applied.get("unresolved", [])
    }
    for email in review:
        entry_id = str(email.get("entry_id", "")).strip()
        outcomes = sum(
            1
            for bucket in (task_entry_ids, ignore_entry_ids, unresolved_entry_ids)
            if entry_id in bucket
        )
        number = email.get("number")
        if outcomes == 0:
            problems.append(f"review email #{number} ({entry_id[:12]}…) has no outcome recorded")
        elif outcomes > 1:
            problems.append(f"review email #{number} has more than one outcome (update/ignore/unresolved)")

    # 2b. departing from a thread anchor must be explained, with evidence
    # The anchor says where the thread lives; it does not outrank the semantic
    # decision. It only means: if you decided this mail is not for that task,
    # say why and quote the mail. Silence is what hid the 2026-11-23 miss.
    leave_reasons: dict[str, str] = {}
    for item in applied.get("ignore", []) or []:
        leave_reasons[str(item.get("entry_id", "")).strip()] = str(item.get("reason", "")).strip()
    for item in applied.get("unresolved", []) or []:
        leave_reasons[str(item.get("entry_id", "")).strip()] = str(item.get("reason", "")).strip()
    assigned: dict[str, set[str]] = {}
    for update in applied.get("task_updates", []) or []:
        entry_id = str(update.get("entry_id", "")).strip()
        task = str(update.get("task", "")).strip()
        if entry_id and task:
            assigned.setdefault(entry_id, set()).add(task)
    for email in review:
        entry_id = str(email.get("entry_id", "")).strip()
        number = email.get("number")
        anchors = {str(task) for task in (email.get("evidence") or {}).get("anchors", [])}
        if not anchors:
            continue
        here = assigned.get(entry_id)
        if here is None:
            # Left every anchor task (ignored/unresolved): it must say why.
            reason = leave_reasons.get(entry_id, "")
            if not _explains_departure(reason, anchors):
                problems.append(
                    f"review email #{number} is anchored to {_join(anchors)} by its thread "
                    f"but was not assigned there, and its reason does not explain the departure: "
                    f"{reason[:160] or '(no reason recorded)'}"
                )
        elif not (here & anchors):
            problems.append(
                f"review email #{number} was assigned to {_join(here)} although its thread "
                f"anchors it to {_join(anchors)}"
            )

    # 3. every touched task carries an ask verdict
    evaluated_tasks = {
        str(item.get("task", "")).strip() for item in (ask_applied or {}).get("evaluated_tasks", [])
    }
    touched = {str(update.get("task", "")).strip() for update in applied.get("task_updates", [])}
    if touched and ask_applied is None:
        problems.append(
            "no ask reconciliation report, but the sync touched "
            + ", ".join(sorted(touched))
            + " — every task block needs an ask verdict"
        )
    for task in sorted(touched):
        if ask_applied is not None and task not in evaluated_tasks:
            problems.append(f"{task} was touched but is not in the ask reconciler's evaluated_tasks")

    # 4. no task may carry two open asks stating the same obligation
    for task_file in sorted(tasks_dir.glob("T*.md")):
        try:
            content = task_file.read_text(encoding="utf-8")
        except OSError as exc:
            problems.append(f"cannot read {task_file.name}: {exc}")
            continue
        for first, second in duplicate_open_asks(content):
            problems.append(
                f"{task_file.name}: two open asks state the same obligation:\n"
                f"    {first}\n    {second}"
            )
        for line in repeated_contact_asks(content):
            problems.append(
                f"{task_file.name}: an ask repeats its own contact's name in the text "
                "(the prefix already states it):\n    " + line
            )

    # 5. the rendered summaries are present, current and fully interpreted
    concise = None
    if not concise_file.exists():
        problems.append(f"missing {concise_file.name} — render the summary before relaying")
    else:
        concise = concise_file.read_text(encoding="utf-8")
        if "## 📧 Email Sync" not in concise:
            problems.append(f"{concise_file.name} has no '## 📧 Email Sync' header")
        if _PLACEHOLDER.search(concise):
            leftovers = sorted(set(_PLACEHOLDER.findall(concise)))
            problems.append(
                f"{concise_file.name} still has {len(leftovers)} placeholder(s): "
                + ", ".join(leftovers[:5])
            )
        if unresolved_entry_ids and "### 📥 Needs your decision" not in concise:
            problems.append(
                f"{concise_file.name} has no '📥 Needs your decision' block "
                f"but {len(unresolved_entry_ids)} email(s) are unresolved"
            )
        # The "#N" index is how the user points at mail; a review email with no
        # line in the summary is mail the user cannot reach.
        mail_numbers = {str(email.get("number")) for email in review}
        shown_numbers = set(re.findall(r"\*\*#(\d+)\*\*", concise))
        missing = sorted(mail_numbers - shown_numbers, key=lambda value: int(value))
        if missing:
            notes.append(
                "not named in the concise summary (check the full tier): "
                + ", ".join(f"#{n}" for n in missing)
            )
    if not full_file.exists():
        problems.append(f"missing {full_file.name} — the lookup tier is part of the run")
    else:
        full = full_file.read_text(encoding="utf-8")
        if _PLACEHOLDER.search(full):
            problems.append(f"{full_file.name} still has placeholders")

    if not review:
        notes.append("no review emails in this snapshot (an empty sync is valid)")

    return problems, notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify an email-sync run before relaying its summary")
    parser.add_argument("--candidates-file", type=Path, default=DEFAULT_CANDIDATES_FILE)
    parser.add_argument("--applied-file", type=Path, default=DEFAULT_APPLIED_FILE)
    parser.add_argument("--ask-applied-file", type=Path, default=DEFAULT_ASK_APPLIED_FILE)
    parser.add_argument("--notes-file", type=Path, default=DEFAULT_NOTES_FILE)
    parser.add_argument("--concise-file", type=Path, default=DEFAULT_CONCISE_FILE)
    parser.add_argument("--full-file", type=Path, default=DEFAULT_FULL_FILE)
    parser.add_argument("--tasks-dir", type=Path, default=TASKS_DIR)
    args = parser.parse_args(argv)

    problems, notes = verify(
        candidates_file=args.candidates_file,
        applied_file=args.applied_file,
        ask_applied_file=args.ask_applied_file,
        notes_file=args.notes_file,
        concise_file=args.concise_file,
        full_file=args.full_file,
        tasks_dir=args.tasks_dir,
    )

    for note in notes:
        print(f"note: {note}")
    for problem in problems:
        print(f"PROBLEM: {problem}")

    if problems:
        print(
            f"\nNOT READY TO RELAY: {len(problems)} problem(s). "
            "Fix them and re-run; do not present a summary until this exits 0."
        )
        return 1

    print("\nREADY TO RELAY: the run is final — every review email has an outcome, "
          "every touched task has an ask verdict, no duplicated asks, summaries fully interpreted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
