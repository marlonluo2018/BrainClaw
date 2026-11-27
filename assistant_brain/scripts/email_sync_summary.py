"""Render the deterministic skeleton of the email-sync summary.

Generates every part of EMAIL_SYNC_FORMAT.md that follows mechanically from
latest-applied.json and the task files (geo grouping, Updated blocks, email
lines, open asks, ignored table, priority actions with merged stale flags,
sync audit), and leaves {{placeholder}} markers where the classifier must add
semantic content (email one-line summaries, non-task suggestions).

Usage:
    py -3 assistant_brain/scripts/email_sync_summary.py
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from followup import find_stale_tasks, parse_task_file
from shared_config import BRAIN_DIR, configure_utf8_stdio, safe_read, _parse_date_field, ask_is_closed

configure_utf8_stdio()

SYNC_RESULTS_DIR = BRAIN_DIR / "sync_results"
DEFAULT_APPLIED_FILE = SYNC_RESULTS_DIR / "latest-applied.json"
DEFAULT_CANDIDATES_FILE = SYNC_RESULTS_DIR / "latest-candidates.json"
DEFAULT_PLAN_FILE = SYNC_RESULTS_DIR / "latest-plan.json"
DEFAULT_ASK_PLAN_FILE = SYNC_RESULTS_DIR / "latest-ask-plan.json"
DEFAULT_ASK_APPLIED_FILE = SYNC_RESULTS_DIR / "latest-ask-applied.json"
DEFAULT_NOTES_FILE = SYNC_RESULTS_DIR / "latest-mail-notes.json"
FLAG_MAP = {
    "China": "🇨🇳",
    "Philippines": "🇵🇭",
    "India": "🇮🇳",
    "Singapore": "🇸🇬",
    "Global": "🌐",
}

ASK_MY_ACTION = re.compile(r"^- \[.\]\s*\{Due: ([^}]+)\}\s*🎯 (?:to (.+?): )?(.+)$")
ASK_WAITING = re.compile(r"^- \{Due: ([^}]+)\}\s*⏳ (.+?): (.+)$")


def _display_date(raw: str) -> str:
    parsed = _parse_date_field(raw)
    if parsed:
        return parsed.strftime("%a %b %d, %Y")
    return raw


def _due_label(due: str, today: date) -> str:
    parsed = _parse_date_field(due)
    if not parsed:
        return due or "TBD"
    if parsed < today:
        return f"{parsed.isoformat()} ({(today - parsed).days}d overdue)"
    return f"{parsed.isoformat()} (in {(parsed - today).days}d)"


def _ask_age(due: str, today: date) -> str | None:
    parsed = _parse_date_field(due)
    return f"{(today - parsed).days}d" if parsed and parsed < today else None


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _email_lines(entry_ids: set[str], candidates: dict[str, dict[str, Any]]) -> list[str]:
    lines = []
    for number in sorted(candidates):
        email = candidates[number]
        if email["entry_id"] not in entry_ids:
            continue
        direction_word = "to" if email["direction"] == "out" else "from"
        target = _first_recipient(email) if direction_word == "to" else email.get("sender", "")
        when = email["received_time"][:16].replace("T", " ")
        lines.append(f"#{number} — {when} — {direction_word} {target}: {{{{summary #{number}}}}}")
    return lines


def _first_recipient(email: dict[str, Any]) -> str:
    recipients = email.get("to_recipients") or []
    if recipients:
        return recipients[0].get("name") or recipients[0].get("address") or ""
    return email.get("sender", "")


def _task_actions(parsed: dict[str, Any], today: date) -> list[str]:
    lines = []
    for ask in parsed["asks_out"]:
        due, person, what = ask["date"], ask["person"], ask["what"]
        age = _ask_age(due, today)
        urgency = f"ask: {age} ago" if age else _due_label(due, today)
        contact = f" — Contact: {person}" if person and person != "Me" else ""
        lines.append(f"🎯 {what}{contact} | {urgency}")
    for ask in parsed["asks_in"]:
        due, person, what = ask["date"], ask["person"], ask["what"]
        age = _ask_age(due, today)
        urgency = f"ask: {age} ago" if age else _due_label(due, today)
        lines.append(f"⏳ {what} — Contact: {person} | {urgency}")
    return lines


def _parse_open_asks(content: str) -> dict[str, Any]:
    """Extract open asks with due-brace support, reusing followup section logic.

    Closure detection delegates to `shared_config.ask_is_closed` so this summary
    and the owed/waiting views can never disagree about what is still open.
    """
    result = {"asks_in": [], "asks_out": [], "last_timeline_date": None}
    section = None
    for line in content.splitlines():
        if line.strip() in ("### Owed to me", "### Waiting on Others"):
            section = "asks_in"
            continue
        if line.strip() in ("### Owed by me", "### My Actions"):
            section = "asks_out"
            continue
        if line.startswith("## ") or line.strip() == "---":
            if section:
                section = None
            continue
        if not line.strip().startswith("-"):
            continue
        if ask_is_closed(line):
            continue
        if section == "asks_in":
            match = ASK_WAITING.match(line)
            if match:
                result["asks_in"].append(
                    {
                        "date": match.group(1).strip(),
                        "person": match.group(2).strip(),
                        "what": match.group(3).strip(),
                        "raw": line.strip(),
                    }
                )
        elif section == "asks_out":
            match = ASK_MY_ACTION.match(line)
            if match:
                result["asks_out"].append(
                    {
                        "date": match.group(1).strip(),
                        "person": (match.group(2) or "Me").strip(),
                        "what": match.group(3).strip(),
                        "raw": line.strip(),
                    }
                )

    timeline_match = re.search(
        r"^## Timeline\s*\n(.*?)(?=^## |\Z)", content, re.MULTILINE | re.DOTALL
    )
    if timeline_match:
        # Accept both ISO and "Wkd Mon DD, YYYY" bullets with 1- or 2-digit days,
        # and take the MAX date: the timeline is not strictly newest-first.
        found_activity_dates = []
        for date_match in re.finditer(r"^- \*\*(.+?)\*\*", timeline_match.group(1), re.MULTILINE):
            parsed_activity = _parse_date_field(date_match.group(1))
            if parsed_activity:
                found_activity_dates.append(parsed_activity)
        if found_activity_dates:
            result["last_timeline_date"] = max(found_activity_dates).isoformat()
    return result


def _priority_rows(
    candidates: dict[str, Any], today: date, stale_entries: list[dict[str, Any]]
) -> tuple[list[str], list[str]]:
    """Render the merged Priority Actions table rows and catch-all lines.

    One row per open ask across ALL active tasks (not only tasks synced this
    run), same-task rows adjacent, sorted by due date (overdue first, TBD
    last, stale first within a tie). Stale flags fold into the `Stale` column
    instead of a separate section. Stale tasks with no open asks get a
    catch-all line under the table. Returns (table_rows, catch_all_lines).
    """
    stale_by_task = {entry["task_id"]: entry for entry in stale_entries}
    entries: list[dict[str, Any]] = []
    no_ask_stale_ids = set(stale_by_task)
    for catalog in candidates.get("task_catalog", []):
        task_id = catalog["task"]
        content = safe_read(BRAIN_DIR.parent / catalog["path"])
        parsed = _parse_open_asks(content) if content else {"asks_in": [], "asks_out": []}
        if not parsed["asks_in"] and not parsed["asks_out"]:
            continue
        no_ask_stale_ids.discard(task_id)
        stale = stale_by_task.get(task_id)
        task_link = f"[{task_id}]({catalog['path']}) {catalog['title']}"
        for kind, asks in (("🎯", parsed["asks_out"]), ("⏳", parsed["asks_in"])):
            for ask in asks:
                person = ask["person"] or ""
                entries.append(
                    {
                        "due_raw": ask["date"],
                        "task_id": task_id,
                        "kind": kind,
                        "task_link": task_link,
                        "action": ask["what"].replace("|", "\\|"),
                        "contact": ("" if person == "Me" else person).replace("|", "\\|"),
                        "stale": bool(stale),
                        "badge": f"⏰{stale['days_inactive']}d" if stale else "",
                    }
                )
    entries.sort(
        key=lambda e: (
            _parse_date_field(e["due_raw"]) or date.max,
            0 if e["stale"] else 1,
            e["task_id"],
            e["kind"],
        )
    )
    rows = [
        f"| {idx} | {e['kind']} | {e['task_link']} | {e['action']} | {e['contact']} "
        f"| {_due_label(e['due_raw'], today)} | {e['badge']} |"
        for idx, e in enumerate(entries, start=1)
    ]
    catch_all = [
        f"- ⏰ [{entry['task_id']}]({entry['path']}) {entry['title']} — "
        f"{entry['days_inactive']}d inactive, no open asks — add a next step or close."
        for entry in stale_entries
        if entry["task_id"] in no_ask_stale_ids
    ]
    return rows, catch_all


def _asks_section_lines(content: str) -> list[str]:
    """Raw bullet lines of the task's `## Asks` section, open and closed."""
    match = re.search(r"^## Asks\s*$(.*?)(?=^## |\Z)", content, re.MULTILINE | re.DOTALL)
    if not match:
        return []
    # "- " and not "-": a `---` horizontal rule also starts with a dash and is
    # not an ask.
    return [line.strip() for line in match.group(1).splitlines() if line.strip().startswith("- ")]


def _ask_identity(line: str) -> tuple[str, str, str, str] | None:
    """(kind, person, what, due) for an ask line; None when the line is not one.

    The due date is NOT part of the identity used for diffing: re-dating an ask
    is an edit, not a close-and-add, and must not read as two changes.
    """
    action = ASK_MY_ACTION.match(line)
    if action:
        return ("my", (action.group(2) or "Me").strip(), action.group(3).strip(), action.group(1).strip())
    waiting = ASK_WAITING.match(line)
    if waiting:
        return ("wait", waiting.group(2).strip(), waiting.group(3).strip(), waiting.group(1).strip())
    return None


def _ask_diff(baseline: list[str], content: str) -> dict[str, Any]:
    """Added / closed asks since the pre-sync image of this task's Asks section.

    `baseline` is the `asks_before` image the apply step recorded; "now" is the
    task file on disk. Both sides are read from files, never from a plan, so an
    entry that apply deduplicated or refused cannot be reported as a change.
    """
    def _record(line: str) -> dict[str, Any]:
        kind, person, what, due = _ask_identity(line)  # type: ignore[misc]
        return {"kind": kind, "person": person, "what": what, "due": due, "line": line}

    before: dict[tuple[str, str, str], dict[str, Any]] = {}
    for line in baseline:
        ident = _ask_identity(line)
        if ident and not ask_is_closed(line):
            before[ident[:3]] = _record(line)

    current: dict[tuple[str, str, str], dict[str, Any]] = {}
    for line in _asks_section_lines(content):
        ident = _ask_identity(line)
        if ident and not ask_is_closed(line):
            current[ident[:3]] = _record(line)

    added = [value for key, value in current.items() if key not in before]
    closed = [value for key, value in before.items() if key not in current]
    return {"added": added, "closed": closed}


def _ask_sources(plans: list[dict[str, Any]], number_by_entry: dict[str, int]) -> list[tuple[str, str, int | None]]:
    """(task, matched fragment, email number) for every ask change a plan asked for.

    The fragment is what the apply step matched a line by, so it is also what a
    diffed ask can be traced back to. Used only for the `#N` shown next to a
    closed ask — no match means no number, never a guessed one.
    """
    entries: list[tuple[str, str, int | None]] = []
    for plan in plans:
        if not isinstance(plan, dict):
            continue
        for update in plan.get("task_updates") or []:
            entry_id = str((update.get("source") or {}).get("entry_id", ""))
            number = number_by_entry.get(entry_id)
            asks = update.get("asks") or {}
            for fragment in (asks.get("complete_my_actions") or []) + (asks.get("remove_waiting") or []):
                entries.append((str(update.get("task", "")), str(fragment), number))
            for field in ("add_my_actions", "add_waiting"):
                for ask in asks.get(field) or []:
                    entries.append((str(update.get("task", "")), str(ask.get("text", "")), number))
    return entries


def _ask_source_number(task_id: str, text: str, sources: list[tuple[str, str, int | None]]) -> int | None:
    target = text.lower().strip()
    for task, fragment, number in sources:
        if task != task_id or number is None:
            continue
        needle = fragment.lower().strip()
        if needle and (needle in target or target in needle):
            return number
    return None


def _audited_task_ids(ask_applied: dict[str, Any] | None) -> set[str]:
    """Tasks the reconciler evaluated, from an applied report's evaluated_tasks.

    The apply report stores `evaluated_tasks` as objects (`{"task": "T153", …}`),
    not bare ids — reading it as a list of strings silently produced a set of
    dict reprs, so "checked, no change" could never be claimed.
    """
    ids: set[str] = set()
    for item in (ask_applied or {}).get("evaluated_tasks") or []:
        task = item.get("task") if isinstance(item, dict) else item
        if task:
            ids.add(str(task))
    return ids


def _collect_ask_diffs(
    applied: dict[str, Any],
    candidates: dict[str, Any],
    plans: list[dict[str, Any]] | None = None,
    ask_applied: dict[str, Any] | None = None,
) -> tuple[dict[str, dict[str, Any]], list[tuple[str, str, int | None]], set[str]]:
    """Diff every task the sync touched, plus the evidence needed to explain it."""
    number_by_entry = {e["entry_id"]: e["number"] for e in candidates.get("emails", [])}
    catalog_by_task = {t["task"]: t for t in candidates.get("task_catalog", [])}
    task_changes = applied.get("task_changes") or {}
    sources = _ask_sources(plans or [], number_by_entry)
    audited = _audited_task_ids(ask_applied)
    diffs: dict[str, dict[str, Any]] = {}
    for task_id, change in task_changes.items():
        catalog = catalog_by_task.get(task_id)
        if not catalog:
            continue
        content = safe_read(BRAIN_DIR.parent / catalog["path"])
        if not content:
            continue
        diffs[task_id] = _ask_diff(change.get("asks_before") or [], content)
    return diffs, sources, audited


def build_summary(
    applied: dict[str, Any],
    candidates: dict[str, Any],
    today: date,
    *,
    plans: list[dict[str, Any]] | None = None,
    ask_applied: dict[str, Any] | None = None,
) -> str:
    by_entry = {e["entry_id"]: e for e in candidates.get("emails", [])}
    number_by_entry = {e["entry_id"]: e["number"] for e in candidates.get("emails", [])}
    email_by_number = {e["number"]: e for e in candidates.get("emails", [])}

    # ---- task sections grouped by geo -------------------------------------
    updates_by_task: dict[str, list[dict[str, Any]]] = {}
    for update in applied.get("task_updates", []):
        updates_by_task.setdefault(update["task"], []).append(update)

    catalog_by_task = {t["task"]: t for t in candidates.get("task_catalog", [])}
    evaluated = {item["task"]: item for item in applied.get("evaluated_tasks", [])}

    # Only tasks with at least one linked email (matched, not rejected) appear.
    task_geo: dict[str, list[str]] = {}
    task_blocks: dict[str, list[str]] = {}
    for task_id in sorted(updates_by_task):
        entry_ids = {u["entry_id"] for u in updates_by_task[task_id]}
        catalog = catalog_by_task.get(task_id)
        if not catalog:
            continue
        geo = catalog.get("geo") or "Other"
        task_geo.setdefault(geo, []).append(task_id)

        evaluated_report = evaluated.get(task_id, {})
        applied_changes = evaluated_report.get("changes", [])
        content = safe_read(BRAIN_DIR.parent / catalog["path"])
        parsed = _parse_open_asks(content) if content else {"asks_in": [], "asks_out": []}
        parsed_last_activity = None
        if content:
            full = parse_task_file(content)
            parsed_last_activity = full.get("last_timeline_date")

        # Header values must come from the task FILE, i.e. post-apply state.
        # The candidate catalog is a pre-apply snapshot, so its `due` is stale
        # whenever this run changed the field — reading it here made the header
        # contradict the task file (e.g. T155 showed Due 2026-10-31 after the
        # apply had moved it to 2026-11-30).
        file_due = None
        if content:
            due_match = re.search(r'^\*\*Due:\*\*\s*(.+)$', content, re.MULTILINE)
            if due_match:
                file_due = due_match.group(1).strip()

        lines = [f"**[{task_id}]({catalog['path']}) {catalog['title']}** | Due: {file_due or catalog['due'] or 'TBD'} | Last activity: {parsed_last_activity or '{{last activity ' + task_id + '}}'}", ""]
        if applied_changes:
            lines.append("Updated:")
            lines.extend(f"- {change}" for change in applied_changes)
        else:
            lines.append("Updated: no changes — already up to date.")
        # A deferred change is one the authority level refused to write. It is
        # reported here and not silently dropped: the user must be able to see
        # what the sync decided it was not allowed to do.
        deferred_changes = evaluated_report.get("deferred", [])
        if deferred_changes:
            lines.append("")
            lines.append("Needs your decision (not written):")
            lines.extend(f"- {change}" for change in deferred_changes)
        email_lines = _email_lines(entry_ids, email_by_number)
        if email_lines:
            lines.append("")
            lines.append("Emails:")
            lines.extend(f"- {line}" for line in email_lines)
        action_lines = _task_actions(parsed, today)
        if action_lines:
            lines.append("")
            lines.append("Actions:")
            lines.extend(f"- {line}" for line in action_lines)
        elif not parsed["asks_in"] and not parsed["asks_out"]:
            lines.append("")
            lines.append("Actions:")
            lines.append("- ⚠️ No next step recorded — please tell me what this task is waiting on.")
        task_blocks.setdefault(geo, []).append("\n".join(lines))

    out: list[str] = []
    snapshot = candidates.get("snapshot", {})
    fetched = str(snapshot.get("fetched_at") or "")[:10]
    out.append(f"## Email Sync Summary ({fetched} snapshot) — {len(candidates.get('emails', []))} emails")
    out.append("")
    for geo in sorted(task_geo):
        out.append(f"### {FLAG_MAP.get(geo, '🌐')} {geo}")
        out.append("")
        blocks = task_blocks[geo]
        out.append("\n\n&nbsp;\n\n".join(blocks))
        out.append("")

    # ---- unresolved (non-task) emails -------------------------------------
    unresolved = applied.get("unresolved", [])
    out.append("---")
    out.append("")
    out.append("### ❌ Non-Task Emails")
    out.append("")
    if unresolved:
        out.append("**Action needed (requires user action; some are small one-offs, some are big tasks):**")
        for item in unresolved:
            number = number_by_entry.get(item["entry_id"], "?")
            email = by_entry.get(item["entry_id"], {})
            direction_word = "to" if email.get("direction") == "out" else "from"
            when = str(email.get("received_time") or "")[:16].replace("T", " ")
            sender = email.get("sender", "")
            out.append("")
            out.append(f"- #{number} — {when} — {direction_word} {sender}: {{{{suggestion #{number}}}}}")
            out.append(f"  - 🎯/⏳ Suggested: {{{{suggestion #{number}}}}}")
            out.append(f"  - 💡 Create task? {{{{create-task #{number}}}}}")
    else:
        out.append("*No unresolved emails this run.*")
    out.append("")

    # ---- ignored / filtered ------------------------------------------------
    out.append("---")
    out.append("")
    out.append("### 🚫 Ignored / Filtered Emails")
    out.append("")
    ignored = applied.get("ignored", [])
    out.append(
        "**Ignored Emails (Informational — read by AI and judged as requiring no action/task; taken from `latest-applied.json`):**"
    )
    if ignored:
        out.append("| # | Sender | Subject | Reason | Entry ID |")
        out.append("|---|--------|---------|--------|----------|")
        for item in ignored:
            number = number_by_entry.get(item["entry_id"], "?")
            out.append(
                f"| **#{number}** | {item.get('sender', '')} | `{item.get('subject', '')}` "
                f"| {item.get('reason', '')} | `{item['entry_id']}` |"
            )
    else:
        out.append("*None this run.*")
    out.append("")
    out.append(
        "*How to restore (\"take it back\"):* `py -3 assistant_brain/scripts/manage_ignore_candidates.py restore <entry_id>` or tell the assistant \"restore email #X\"."
    )
    out.append("")
    filtered = [e for e in candidates.get("emails", []) if e.get("review_status") == "filtered"]
    out.append(
        "**Filtered Emails (deterministic system noise — auto-replies, OTP passcodes, recurring broadcasts; "
        "listed so a wrong filter is visible — ask the assistant to review any item that should not be here):**"
    )
    if filtered:
        out.append("| # | Sender | Subject | Filter reason |")
        out.append("|---|--------|---------|---------------|")
        for item in filtered:
            out.append(
                f"| **#{item.get('number', '?')}** | {item.get('sender', '')} "
                f"| `{item.get('subject', '')}` | {item.get('deterministic_reason', '')} |"
            )
    else:
        out.append("*None this run.*")
    out.append("")

    # ---- process observations (semantic) -----------------------------------
    out.append("---")
    out.append("")
    out.append("### 📝 Process Observations")
    out.append("")
    out.append("{{process observations — only if new findings; else delete this section}}")
    out.append("")

    # ---- ask changes this sync (full tier only) ----------------------------
    ask_diffs, ask_sources, _audited = _collect_ask_diffs(applied, candidates, plans, ask_applied)
    if ask_diffs:
        out.append("---")
        out.append("")
        out.append("### 🔁 Ask Changes This Sync")
        out.append("")
        rows = []
        for task_id in sorted(ask_diffs):
            catalog = catalog_by_task.get(task_id)
            link = f"[{task_id}]({catalog['path']}) {catalog['title']}" if catalog else task_id
            for item in ask_diffs[task_id]["added"]:
                icon = "🎯" if item["kind"] == "my" else "⏳"
                number = _ask_source_number(task_id, item["what"], ask_sources)
                source = f"#{number}" if number else "—"
                rows.append(f"| {link} | ➕ {icon} | {item['what'].replace('|', chr(92) + '|')} | added · {source} |")
            for item in ask_diffs[task_id]["closed"]:
                icon = "🎯" if item["kind"] == "my" else "⏳"
                number = _ask_source_number(task_id, item["what"], ask_sources)
                source = f"#{number}" if number else "—"
                rows.append(f"| {link} | ✖ {icon} | {item['what'].replace('|', chr(92) + '|')} | closed · {source} |")
        added_total = sum(len(d["added"]) for d in ask_diffs.values())
        closed_total = sum(len(d["closed"]) for d in ask_diffs.values())
        out.append(f"+{added_total} added, −{closed_total} closed this run.")
        out.append("")
        if rows:
            out.append("| Task | Change | Ask | Note |")
            out.append("|------|--------|-----|------|")
            out.extend(rows)
        else:
            out.append("*Checked, no ask change.*")
        out.append("")

    # ---- priority actions (merged with stale flags) -------------------------
    stale = find_stale_tasks(today)
    rows, stale_no_asks = _priority_rows(candidates, today, stale)
    unresolved_rows = [
        f"| — | ❓ | (Non-Task #{number_by_entry.get(item['entry_id'], '?')}) "
        f"| {{{{suggestion #{number_by_entry.get(item['entry_id'], '?')}}}}} | | | |"
        for item in unresolved
    ]
    out.append("---")
    out.append("")
    out.append("### ✅ Priority Actions")
    out.append("")
    if rows or unresolved_rows:
        out.append("| # | Type | Task | Action | Contact | Due | Stale |")
        out.append("|---|------|------|--------|---------|-----|-------|")
        out.extend(rows)
        out.extend(unresolved_rows)
    else:
        out.append("*No open actions this run.*")
    out.append("")
    out.extend(stale_no_asks)
    out.append("")

    # ---- sync audit ----------------------------------------------------------
    out.append("---")
    out.append("")
    out.append("### 📋 Sync Audit — Files Modified")
    out.append("")
    out.append("| File | Changes |")
    out.append("|------|---------|")
    modified = unchanged = 0
    for item in applied.get("evaluated_tasks", []):
        if item.get("updated"):
            modified += 1
            changes = "; ".join(item.get("changes", [])) or "no changes"
            out.append(f"| `{item['file']}` | {changes} |")
        else:
            unchanged += 1
            out.append(f"| `{item['file']}` | no changes |")
    audit = applied.get("audit", {})
    out.append("")
    out.append(
        f"Total: {modified} files modified, {unchanged} unchanged. "
        f"(Also: {audit.get('ignore_candidates_added', 0)} emails added to the incremental ignore pool; "
        f"{audit.get('unresolved_count', len(unresolved))} emails unresolved for user review.)"
    )
    return "\n".join(out) + "\n"


def build_concise_summary(
    applied: dict[str, Any],
    candidates: dict[str, Any],
    today: date,
    full_path: str | None = None,
    *,
    plans: list[dict[str, Any]] | None = None,
    ask_applied: dict[str, Any] | None = None,
) -> str:
    """Render the concise tier: one block per task, mail-first.

    Layout: a block per task holding Changed → Do now → Waiting on, then the
    non-task decisions and a one-line volume footer.

    `Changed` carries EVERY email that changed the task, inbound or outbound:
    a sent mail that added an ask, timeline entry, or field is a change to the
    record and must be reported (Marlon, 2026-11-05). Mail that changed nothing
    lands in the "_No new event, already recorded_" trailer instead.

    One deliberate omission remains: field edits (Due, Scope, Tags, Notes,
    Contacts) with no email behind them — there is no mail line to carry them.

    Semantic content (per-mail one-liners, non-task suggestions) stays as
    {{placeholders}} for the classifier; volume is collapsed to counts.
    """
    by_entry = {e["entry_id"]: e for e in candidates.get("emails", [])}
    number_by_entry = {e["entry_id"]: e["number"] for e in candidates.get("emails", [])}
    catalog_by_task = {t["task"]: t for t in candidates.get("task_catalog", [])}
    evaluated = {item["task"]: item for item in applied.get("evaluated_tasks", [])}
    stale_by_task = {e["task_id"]: e for e in find_stale_tasks(today)}

    updates_by_task: dict[str, list[dict[str, Any]]] = {}
    for update in applied.get("task_updates", []):
        updates_by_task.setdefault(update["task"], []).append(update)

    out: list[str] = []
    snapshot = candidates.get("snapshot", {})
    fetched_raw = str(snapshot.get("fetched_at") or "")[:10]
    parsed_fetched = _parse_date_field(fetched_raw)
    fetched_label = parsed_fetched.strftime("%a %b %d, %Y") if parsed_fetched else fetched_raw
    unresolved = applied.get("unresolved", [])
    ignored = applied.get("ignored", [])
    filtered = [e for e in candidates.get("emails", []) if e.get("review_status") == "filtered"]
    out.append(
        f"## 📧 Email Sync — {fetched_label} · {len(candidates.get('emails', []))} emails"
    )
    out.append("")
    # Ask changes are diffed before the header so the tally line can state them;
    # they are also what the per-task 🔁 line and the ➕/✖ markers render.
    ask_diffs, ask_sources, audited_tasks = _collect_ask_diffs(applied, candidates, plans, ask_applied)
    task_changes = applied.get("task_changes") or {}
    added_total = sum(len(diff["added"]) for diff in ask_diffs.values())
    closed_total = sum(len(diff["closed"]) for diff in ask_diffs.values())
    # Changes a tightened authority refused to write must be visible in the
    # concise tier too, or "observe"/"needs_review" would be silent data loss.
    deferred_count = sum(len(item.get("deferred") or []) for item in evaluated.values())
    decision_count = len(unresolved) + deferred_count
    # Count only tasks that actually changed: an evaluated task with no write
    # is not "updated" and must not inflate the tally.
    tasks_with_changes = {
        task_id
        for task_id, updates in updates_by_task.items()
        if any(update.get("updated") for update in updates)
    }
    # Unique emails, not per-task records: one email that updates two tasks
    # appears in both blocks but is still a single email in the tally.
    changed_mail_total = len(
        {
            update["entry_id"]
            for updates in updates_by_task.values()
            for update in updates
            if update.get("updated")
        }
    )
    ask_tally = ""
    if added_total or closed_total:
        ask_tally = " · Asks"
        if added_total:
            ask_tally += f" +{added_total}"
        if closed_total:
            ask_tally += f" −{closed_total}"
    out.append(
        f"**{len(tasks_with_changes)} tasks updated ({changed_mail_total} emails){ask_tally} · "
        f"{decision_count} need your decision · "
        f"{len(ignored) + len(filtered)} ignored/filtered**"
    )
    out.append("")

    # ---- per-task blocks --------------------------------------------------
    # Layout: one block per task, and inside it Changed → Do now → Waiting on.
    # Rationale:
    #  * Per-task grouping makes every line self-identifying; a flat list
    #    repeats the same task several times and the reader loses the thread.
    #  * `Changed` carries EVERY email that changed the task, inbound OR
    #    outbound. A sent mail that added a timeline entry / ask / field is a
    #    change to the record and the user must see it (Marlon, 2026-11-05).
    #    Mail that changed nothing here lands in the trailer line instead.
    #  * Field edits (Due, Scope, Tags, Notes) with no email behind them are
    #    still not reported — there is no email line to carry them.
    soon_cutoff = today + timedelta(days=3)
    task_blocks: dict[str, dict[str, Any]] = {}
    for task_id in sorted(updates_by_task):
        catalog = catalog_by_task.get(task_id)
        if not catalog:
            continue
        content = safe_read(BRAIN_DIR.parent / catalog["path"])
        if not content:
            continue
        parsed = _parse_open_asks(content)

        inbound: list[tuple[str, int, dict[str, Any]]] = []
        already_linked: list[int] = []
        for update in updates_by_task[task_id]:
            email = by_entry.get(update["entry_id"])
            if not email:
                continue
            # Every direction counts: a sent mail that changed the task is a
            # change the user must see, and the same goes for calendar items.
            number = number_by_entry.get(update["entry_id"], 0)
            # An email that changed nothing here was already on the timeline —
            # it is not news, but its number is still worth showing so the user
            # can reference it.
            if not update.get("updated"):
                already_linked.append(number)
                continue
            # Sort chronologically: received_time is ISO, so the raw string
            # orders correctly and keeps the time-of-day (a plain date key
            # would collapse same-day mail into number order).
            received_raw = str(email.get("received_time") or "")
            inbound.append((received_raw, number, email))
        inbound.sort(key=lambda x: (x[0], x[1]))
        already_linked.sort()

        do_now: list[tuple[date | None, dict[str, Any], str]] = []
        waiting: list[tuple[date | None, dict[str, Any], str]] = []
        for kind, asks in (("🎯", parsed["asks_out"]), ("⏳", parsed["asks_in"])):
            for ask in asks:
                due = _parse_date_field(ask["date"])
                if kind == "🎯":
                    # An undated action still needs doing; surface it after dated ones.
                    if due is None or due <= soon_cutoff:
                        do_now.append((due, ask, kind))
                elif kind == "⏳":
                    # Waiting items with no date (e.g. "wait for Hong Yang to
                    # react") are exactly what the user must not lose track of,
                    # so TBD waits are kept rather than filtered out.
                    if due is None or due <= today:
                        waiting.append((due, ask, kind))
        do_now.sort(key=lambda r: r[0] or soon_cutoff)
        waiting.sort(key=lambda r: r[0] or soon_cutoff)

        # Urgency key for ordering task blocks: earliest dated item, undated last.
        urgency = min(
            [r[0] for r in do_now + waiting if r[0] is not None],
            default=date.max,
        )
        task_blocks[task_id] = {
            "path": catalog["path"],
            "title": catalog["title"],
            "inbound": inbound,
            "already_linked": already_linked,
            "do_now": do_now,
            "waiting": waiting,
            "urgency": urgency,
            "ask_diff": ask_diffs.get(task_id),
            "timeline_added": len((task_changes.get(task_id) or {}).get("timeline_added") or []),
            "linked_numbers": sorted(
                {number_by_entry.get(update["entry_id"], 0) for update in updates_by_task[task_id]} - {0}
            ),
        }

    def _short_when(due: date | None) -> str:
        if due is None:
            return "no date"
        # %-d is glibc-only; build the short date portably.
        short = f"{due.strftime('%b')} {due.day}"
        return f"**overdue {short}**" if due < today else f"due {short}"

    def _mail_line(number: int, email: dict[str, Any]) -> str:
        """One line per email, led by when + which email. The summary is read,
        then used as a key into the mailbox, so the timestamp and #N come first.

        Sent mail is shown as "to {recipient}" rather than by its sender,
        which is always the user — the recipient is the informative part.
        Received mail is shown as "from {sender}": an arrow alone reads as
        "sent to", which is the opposite of what a received mail means.
        """
        direction = email.get("direction")
        if direction == "calendar":
            label, who = "🗓", email.get("sender", "")
        elif direction == "out":
            to_names = [r.get("name", "") for r in (email.get("to_recipients") or []) if r.get("name")]
            cc_names = [r.get("name", "") for r in (email.get("cc_recipients") or []) if r.get("name")]
            # Name the first two To recipients and collapse the rest (cc included)
            # into "+N", so a wide send does not read as if it went to one person.
            if to_names:
                shown = to_names[:2]
                hidden = (len(to_names) - len(shown)) + len(cc_names)
                who = ", ".join(shown)
                if hidden:
                    who += f" +{hidden}"
            else:
                # A group send (BCC) carries no To recipients — say so rather
                # than claiming one unknown addressee.
                who = "BCC"
                if cc_names:
                    who += " (cc " + ", ".join(cc_names[:2]) + ")"
            label = "to"
        else:
            who, label = email.get("sender", ""), "from"
        when = str(email.get("received_time") or "")[:16].replace("T", " ")
        if len(when) == 16:
            when = when[5:]  # MM-DD HH:MM — the year belongs in the header
        return f"- `{when}` **#{number}** {label} {who} — {{{{mail #{number}}}}}"

    ordered = sorted(task_blocks.items(), key=lambda kv: (kv[1]["urgency"], kv[0]))
    for task_id, block in ordered:
        out.append(f"### 📌 [{task_id}]({block['path']}) {block['title']}")
        out.append("")

        # One meta line per task so "what changed here" is countable without
        # re-reading the lists. Ask changes are stated even when zero: a silent
        # absence is exactly how a missed ask went unnoticed (2026-11-11).
        meta: list[str] = []
        if task_id in task_changes:
            meta.append(f"📧 时间线 +{block['timeline_added']}")
        diff = block["ask_diff"]
        if diff is not None:
            added_n, closed_n = len(diff["added"]), len(diff["closed"])
            if added_n or closed_n:
                segment = "🔁 Asks"
                if added_n:
                    segment += f" +{added_n}"
                if closed_n:
                    segment += f" −{closed_n}"
            else:
                segment = "🔁 Asks 无变化"
                if task_id in audited_tasks and block["linked_numbers"]:
                    refs = ", ".join(f"#{n}" for n in block["linked_numbers"])
                    segment += f" (已核 {refs})"
            meta.append(segment)
        if meta:
            out.append(" · ".join(meta))
            out.append("")

        added_keys = {
            (item["kind"], item["person"], item["what"]) for item in (diff or {}).get("added", [])
        }
        # Traceability is as important for a new obligation as for a closed one:
        # the user needs the mail number to check what created it.
        added_sources = {
            (item["kind"], item["person"], item["what"]): _ask_source_number(
                task_id, item["what"], ask_sources
            )
            for item in (diff or {}).get("added", [])
        }

        if block["inbound"]:
            out.append(f"**📧 Changed ({len(block['inbound'])})**")
            out.append("")
            for _when, number, email in block["inbound"]:
                out.append(_mail_line(number, email))
            out.append("")

        if block["do_now"]:
            out.append("**🎯 Do now**")
            out.append("")
            for due, ask, kind in block["do_now"]:
                what = ask["what"].replace("\n", " ")
                if len(what) > 160:
                    what = what[:157].rstrip() + "…"
                person = ask["person"] if ask["person"] not in ("", "Me") else ""
                contact = f" — {person}" if person else ""
                key = ("my", ask["person"], ask["what"])
                mark = "➕ " if key in added_keys else ""
                source = added_sources.get(key)
                suffix = f" · #{source}" if source else ""
                out.append(f"- {mark}{kind} {what}{contact} | {_short_when(due)}{suffix}")
            out.append("")

        if block["waiting"]:
            out.append("**⏳ Waiting on**")
            out.append("")
            for due, ask, kind in block["waiting"]:
                what = ask["what"].replace("\n", " ")
                if len(what) > 160:
                    what = what[:157].rstrip() + "…"
                person = ask["person"] if ask["person"] not in ("", "Me") else ""
                contact = f" — {person}" if person else ""
                key = ("wait", ask["person"], ask["what"])
                mark = "➕ " if key in added_keys else ""
                source = added_sources.get(key)
                suffix = f" · #{source}" if source else ""
                out.append(f"- {mark}{kind} {what}{contact} | {_short_when(due)}{suffix}")
            out.append("")

        # A closed ask is gone from the lists above, so it needs its own block:
        # otherwise "I closed the thing you were waiting on" is invisible.
        closed = (diff or {}).get("closed") or []
        if closed:
            out.append("**✖ 已关闭**")
            out.append("")
            for item in closed:
                what = item["what"].replace("\n", " ")
                if len(what) > 160:
                    what = what[:157].rstrip() + "…"
                icon = "🎯" if item["kind"] == "my" else "⏳"
                person = item["person"] if item["person"] not in ("", "Me") else ""
                contact = f" — {person}" if person else ""
                number = _ask_source_number(task_id, item["what"], ask_sources)
                source = f" · #{number}" if number else ""
                out.append(f"- ✖ {icon} {what}{contact}{source}")
            out.append("")

        # Emails already on the timeline still get their numbers listed: the
        # user reads the sync to find mail by number, so dropping them silently
        # would make the snapshot look smaller than it was.
        if block["already_linked"]:
            refs = ", ".join(f"#{n}" for n in block["already_linked"])
            out.append(f"_No new event, already recorded: {refs}_")
            out.append("")

    # ---- needs your decision (never collapsed) ----------------------------
    if unresolved:
        out.append("### 📥 Needs your decision")
        out.append("")
        for item in unresolved:
            number = number_by_entry.get(item["entry_id"], "?")
            email = by_entry.get(item["entry_id"], {})
            sender = email.get("sender", "")
            subject = (email.get("subject") or "").strip()
            if len(subject) > 70:
                subject = subject[:67].rstrip() + "…"
            out.append(f"- 📥 #{number} — from {sender} · {subject} — {{{{create-task #{number}}}}}")
        out.append("")

    # ---- volume collapsed to counts ---------------------------------------
    if ignored or filtered:
        parts = []
        if ignored:
            parts.append(f"{len(ignored)} ignored")
        if filtered:
            parts.append(f"{len(filtered)} filtered system noise")
        out.append(
            "🗑 " + ", ".join(parts)
            + " · restore: `py -3 assistant_brain/scripts/manage_ignore_candidates.py restore <entry_id>`"
        )
        out.append("")

    modified = sum(1 for i in applied.get("evaluated_tasks", []) if i.get("updated"))
    tail = f"📋 {modified} files modified"
    if full_path:
        tail += f" · full detail: `{full_path}`"
    out.append(tail)
    return "\n".join(out) + "\n"


def _apply_notes(text: str, notes: dict[str, Any]) -> str:
    """Fill the classifier's semantic placeholders from the sidecar notes file.

    Keeping the notes in a sidecar is what lets the summary be rendered AFTER
    the ask reconciliation without losing the per-mail one-liners: the render is
    a pure function of (task state, notes), so it can run once, at the end.
    """
    mail = {str(key): str(value) for key, value in (notes.get("mail") or {}).items()}
    create = {str(key): str(value) for key, value in (notes.get("create_task") or {}).items()}

    def _mail_sub(match: re.Match[str]) -> str:
        return mail.get(match.group(1), match.group(0))

    def _create_sub(match: re.Match[str]) -> str:
        return create.get(match.group(1), match.group(0))

    text = re.sub(r"\{\{(?:mail|summary|suggestion) #(\d+)\}\}", _mail_sub, text)
    text = re.sub(r"\{\{create-task #(\d+)\}\}", _create_sub, text)
    observations = [str(line).strip() for line in notes.get("process_observations") or [] if str(line).strip()]
    if observations:
        text = re.sub(
            r"\{\{process observations[^}]*\}\}",
            "\n".join(f"- {line}" for line in observations),
            text,
        )
    else:
        # No observations is the common case, and leaving the instruction text in
        # the document made the full tier look unfinished — the verify gate caught
        # it as a surviving placeholder on 2026-11-18. The section is omitted
        # entirely, per EMAIL_SYNC_FORMAT.md ("only if new findings").
        text = re.sub(
            r"---\n\n### 📝 Process Observations\n\n\{\{process observations[^}]*\}\}\n\n?",
            "",
            text,
        )
    return text


def _optional_json(path: Path) -> dict[str, Any] | None:
    if not path.exists():
        return None
    return _load_json(path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Render the deterministic email-sync summary skeleton")
    parser.add_argument("--applied-file", default=str(DEFAULT_APPLIED_FILE))
    parser.add_argument("--candidates-file", default=str(DEFAULT_CANDIDATES_FILE))
    parser.add_argument("--output-file", default=None, help="Write the skeleton here instead of stdout")
    parser.add_argument(
        "--tier",
        choices=("full", "concise"),
        default="full",
        help="full = detailed skeleton (default); concise = the short action-only summary",
    )
    parser.add_argument(
        "--full-path",
        default="assistant_brain/sync_results/latest-summary-full.md",
        help="Path shown in the concise tier's footer for the full summary",
    )
    parser.add_argument("--plan-file", default=str(DEFAULT_PLAN_FILE))
    parser.add_argument("--ask-plan-file", default=str(DEFAULT_ASK_PLAN_FILE))
    parser.add_argument("--ask-applied-file", default=str(DEFAULT_ASK_APPLIED_FILE))
    parser.add_argument(
        "--notes-file",
        default=str(DEFAULT_NOTES_FILE),
        help="Classifier semantic notes (per-mail one-liners, create-task decisions)",
    )
    args = parser.parse_args()

    applied = _load_json(Path(args.applied_file))
    candidates = _load_json(Path(args.candidates_file))
    if str(applied.get("snapshot_id", "")) != str(candidates.get("snapshot_id", " ")):
        raise SystemExit(
            "applied snapshot_id does not match candidates snapshot_id — refusing to render"
        )

    ask_applied = _optional_json(Path(args.ask_applied_file))
    if ask_applied is not None and str(ask_applied.get("snapshot_id", "")) != str(
        applied.get("snapshot_id", " ")
    ):
        # Left over from an earlier run: dropping it leaves the task blocks
        # without an ask verdict, which the relay check catches. Rendering it
        # would attribute yesterday's ask edits to today's sync.
        print("warning: ignoring a stale latest-ask-applied.json (snapshot mismatch)", file=sys.stderr)
        ask_applied = None
    plans = []
    for path in (Path(args.plan_file), Path(args.ask_plan_file)):
        plan = _optional_json(path)
        if plan and str(plan.get("snapshot_id", "")) == str(applied.get("snapshot_id", " ")):
            plans.append(plan)
    notes = _optional_json(Path(args.notes_file)) or {}
    if notes and str(notes.get("snapshot_id", "")) != str(applied.get("snapshot_id", " ")):
        # A stale one-liner set would silently describe the wrong mail.
        print("warning: ignoring a stale latest-mail-notes.json (snapshot mismatch)", file=sys.stderr)
        notes = {}

    today = datetime.now().date()
    if args.tier == "concise":
        summary = build_concise_summary(
            applied, candidates, today, args.full_path, plans=plans, ask_applied=ask_applied
        )
    else:
        summary = build_summary(applied, candidates, today, plans=plans, ask_applied=ask_applied)
    summary = _apply_notes(summary, notes)
    if args.output_file:
        Path(args.output_file).write_text(summary, encoding="utf-8")
        print(args.output_file)
    else:
        print(summary)


if __name__ == "__main__":
    main()
