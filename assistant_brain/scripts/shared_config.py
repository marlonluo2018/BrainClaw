"""Shared configuration for BrainClaw scripts.

Single source of truth for thresholds: ../views_config.md, parsed at import
time by _build_stale_thresholds() and _build_ask_patterns(). Edit the Markdown
table, not this file; this module only supplies fallbacks for a table that
cannot be read.
"""

import re
import sys
from datetime import date, datetime, timedelta
from dataclasses import dataclass, field
from pathlib import Path


def configure_utf8_stdio() -> None:
    """Use UTF-8 for CLI output without replacing captured/test streams."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, OSError, ValueError):
                pass


def _parse_date_field(raw: str):
    """Parse a date field value supporting both YYYY-MM-DD and Wkd Mon DD, YYYY formats.

    Day-of-month accepts one or two digits: task timelines are written both as
    "Mon Nov 02, 2026" and "Mon Nov 3, 2026" (the latter is what the apply step
    and hand-written entries produce). Requiring \\d{2} silently dropped every
    single-digit-day entry, which made "Last activity", ask ages, and timeline
    parsing wrong without any error.
    """
    raw = raw.strip()
    # Try ISO first
    m = re.match(r'(\d{4}-\d{2}-\d{2})', raw)
    if m:
        try:
            return date.fromisoformat(m.group(1))
        except ValueError:
            pass
    # Try new format: Wkd Mon DD, YYYY (DD = 1 or 2 digits)
    m2 = re.match(r'[A-Z][a-z]{2} [A-Z][a-z]{2} \d{1,2}, \d{4}', raw)
    if m2:
        try:
            return datetime.strptime(m2.group(0), '%a %b %d, %Y').date()
        except ValueError:
            pass
    return None

BRAIN_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BRAIN_DIR.parent


# Closure markers for Asks lines. The marker is frequently NOT at the start of
# the line — `- {Due: TBD} ⏳ ~~Xiao Han: provide stats~~ **resolved 11/2**` —
# so checking `startswith('- ~~')` alone silently surfaced finished work as
# outstanding, sending the user to chase something already done.
_ASK_CLOSURE_SUBSTRINGS = (
    "~~",
    "**resolved",
    "**withdrawn",
    "**cancelled",
    "**dropped",
    "no longer needed",
)
_ASK_CLOSURE_PATTERNS = (
    re.compile(r"\bresolved\s+\d", re.IGNORECASE),
    re.compile(r"\bwithdrawn\s+\d", re.IGNORECASE),
    re.compile(r"\bcancelled\s+(by|on)\b", re.IGNORECASE),
)


# Asks line grammar — the single implementation.
#
# Three consumers used to carry their own idea of what an Asks line looks like:
# views_config.md described a grep pattern that matched nothing in real data,
# dashboard.py had two ad-hoc regexes, and email_sync_summary.py had two more
# with a different date form. They disagreed on which lines count as open asks.
#
# The real shape, as written by TASK_WORKFLOW.md and as found in tasks/T*.md:
#   - [ ] {Due: Wkd Mon DD, YYYY} 🎯 [to {person}: ]{what}
#   - {Due: Wkd Mon DD, YYYY} ⏳ {person}: {what}
# Both accept an ISO date in place of the display form, and the owed-by-me line
# may omit its recipient (an internal self-action).
_ASK_DUE = r'\{Due:\s*([^}]+?)\s*\}'
_ASK_MY_ACTION = re.compile(
    r'^- \[.\]\s*' + _ASK_DUE + r'\s*🎯\s*(?:to (.+?): )?(.+)$'
)
_ASK_WAITING = re.compile(
    r'^-\s*' + _ASK_DUE + r'\s*⏳\s*(?:(.+?): )?(.+)$'
)


@dataclass(frozen=True)
class AskLine:
    """One parsed Asks line: which direction it points, its due date and body."""

    direction: str      # 'out' (owed by me) or 'in' (waiting on others)
    due: str            # raw due value, e.g. "Fri Oct 23, 2026" or "TBD"
    person: str         # counterparty, empty for an internal self-action
    what: str           # the action itself
    raw: str            # the original line, for round-tripping


def parse_ask_line(line: str) -> AskLine | None:
    """Parse one Asks line, or return None when it is not one.

    This is the only place the Asks grammar is implemented. dashboard.py and
    email_sync_summary.py call it instead of carrying their own patterns.
    """
    text = line.rstrip()
    m = _ASK_MY_ACTION.match(text)
    if m:
        return AskLine('out', m.group(1), (m.group(2) or '').strip(), m.group(3).strip(), text)
    m = _ASK_WAITING.match(text)
    if m:
        return AskLine('in', m.group(1), (m.group(2) or '').strip(), m.group(3).strip(), text)
    return None


def ask_is_open(line: str) -> bool:
    """True when the line is a live (unclosed) Asks item."""
    return parse_ask_line(line) is not None and not ask_is_closed(line)


def ask_is_closed(line: str) -> bool:
    """True when an Asks line is already fulfilled, withdrawn, or cancelled.

    Shared by followup.py (owed/waiting views, staleness) and
    email_sync_summary.py (concise digest) so both agree on what is still open.
    """
    s = line.strip()
    if s.startswith(("- [x]", "- [✅]")):
        return True
    low = s.lower()
    if any(token in low for token in _ASK_CLOSURE_SUBSTRINGS):
        return True
    return any(pattern.search(s) for pattern in _ASK_CLOSURE_PATTERNS)


# Staleness thresholds (days).
# Single authoritative source: ../views_config.md "Staleness Thresholds" table.
# Parsed at import time; do NOT hardcode priority thresholds in callers.
_STALE_THRESHOLD_FALLBACK = {"P1": 3, "P2": 7, "P3": 14}


def _build_stale_thresholds() -> dict:
    """Parse the staleness table from views_config.md.

    Rows in the table look like "| P1 (active) | 3 days no Timeline activity |".
    Only rows whose first column starts with a priority code are taken; the
    qualitative rows below them (blocked tasks, waiting-on-stakeholder) are
    display guidance for the model, not priority thresholds.

    A parse failure is reported on stderr instead of failing the import, because
    every view command imports this module: a malformed table must not make the
    assistant unable to answer at all. The fallback values are the ones the
    table held when this parser was written.
    """
    config = BRAIN_DIR / 'views_config.md'
    if not config.exists():
        return dict(_STALE_THRESHOLD_FALLBACK)
    try:
        text = config.read_text(encoding='utf-8')
    except OSError as exc:
        print(f"warning: cannot read {config}: {exc}", file=sys.stderr)
        return dict(_STALE_THRESHOLD_FALLBACK)

    thresholds: dict = {}
    in_section = False
    for line in text.split('\n'):
        if line.startswith('## '):
            in_section = line.strip().lower().startswith('## staleness thresholds')
            continue
        if not in_section:
            continue
        m = re.match(r'^\|\s*(P\d)\b[^|]*\|\s*(\d+)\s*days?', line)
        if m:
            thresholds[m.group(1)] = int(m.group(2))

    if not thresholds:
        print(
            f"warning: no staleness thresholds found in {config}; "
            "using built-in defaults",
            file=sys.stderr,
        )
        return dict(_STALE_THRESHOLD_FALLBACK)
    return thresholds


STALE_THRESHOLDS = _build_stale_thresholds()

# Fallback for a task whose priority is missing or unrecognised. It must be one
# of the configured tiers, never a number outside them: the previous literal 10
# was neither P1 (3), P2 (7) nor P3 (14), so such a task was judged stale on a
# rule that no configuration file stated.
DEFAULT_STALE_DAYS = STALE_THRESHOLDS.get("P3", _STALE_THRESHOLD_FALLBACK["P3"])


def stale_threshold(priority: str | None) -> int:
    """Days of inactivity after which a task is stale, for one priority.

    Callers must use this instead of STALE_THRESHOLDS.get(..., literal): an
    unknown priority falls back to the least aggressive configured tier.
    """
    return STALE_THRESHOLDS.get(priority or "P3", DEFAULT_STALE_DAYS)

# Process matching rules — used by followup.py and dashboard.py.
# Single authoritative source: process/README.md index table.
# Parsed at import time; do NOT hardcode process mappings here.
def _build_process_match_rules() -> list:
    rules = []
    readme = BRAIN_DIR / 'process' / 'README.md'
    if not readme.exists():
        return rules
    current_geo = None
    for line in readme.read_text(encoding='utf-8').split('\n'):
        hdr = re.match(r'^##\s+(.+)$', line)
        if hdr:
            section = hdr.group(1).strip()
            current_geo = None if section == 'Global' else section
            continue
        m = re.match(r'^\|\s*([^|]+?)\s*\|\s*\[`([^`]+)`\]\(([^)]+)\)\s*\|\s*([^|]+)\|', line)
        if m:
            file_path = m.group(3).strip()
            keywords = [k.strip().lower() for k in m.group(4).split(',') if k.strip()]
            if file_path and keywords:
                rules.append({"keywords": keywords, "geo": current_geo, "file": file_path})
    return rules


PROCESS_MATCH_RULES = _build_process_match_rules()


# Timeline tag alias mapping — normalises legacy tags to canonical form
TAG_ALIASES = {
    "Email Sent": "email-out",
    "Email Forwarded": "email-out",
    "email sent": "email-out",
    "Email-out": "email-out",
    "Email Received": "email-in",
    "Email-in": "email-in",
    "email received": "email-in",
    "Email": "email-in",
    "Slack": "slack",
    "Slack-in": "slack",
    "slack-in": "slack",
    "Slack-out": "slack",
    "Slack from Tao Han": "slack",
    "Call/Meeting": "meeting",
    "Meeting": "meeting",
    "Meeting Scheduled": "meeting",
    "Update": "update",
    "Action": "update",
    "Task Created": "created",
    "Created": "created",
    "Decision": "decision",
    "Decision Received": "decision",
    "Completed": "milestone",
    "Completion": "milestone",
}


def normalize_tag(raw_tag: str) -> str:
    """Return canonical lowercase-kebab tag, resolving legacy aliases."""
    return TAG_ALIASES.get(raw_tag, raw_tag.lower())


def safe_read(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8')
    except (FileNotFoundError, UnicodeDecodeError):
        return ""


# --- Task scanning (replaces queue.md parsing) ---

EVENTS_WINDOW_DAYS = 14

STATUS_ICONS = {"Not Started": "📋", "In Progress": "⏳", "Blocked": "🔴"}
ICON_TO_STATUS = {"📋": "Not Started", "⏳": "In Progress", "🔴": "Blocked"}


@dataclass
class ScannedTask:
    id: str
    title: str
    status: str
    priority: str
    geo: str
    due: str
    path: str
    created: str = ""
    completed: str = ""
    parent: str = ""
    subtask_ids: list = field(default_factory=list)
    is_master: bool = False
    recurring_id: str = ""


@dataclass
class ScannedEvent:
    date_str: str
    icon: str
    description: str
    raw_line: str


def _parse_task_frontmatter(content: str, rel_path: str) -> ScannedTask | None:
    """Parse frontmatter fields from a task file."""
    title_m = re.match(r'^#\s+T(\d+):\s*(.+)$', content, re.MULTILINE)
    if not title_m:
        return None

    tid = f"T{title_m.group(1)}"
    title = title_m.group(2).strip()

    def field_val(name):
        m = re.search(rf'^\*\*{name}:\*\*\s*(.+)$', content, re.MULTILINE)
        return m.group(1).strip() if m else ""

    status_raw = field_val("Status")
    status = "Unknown"
    for icon, st in ICON_TO_STATUS.items():
        if icon in status_raw:
            status = st
            break
    if "✅" in status_raw:
        status = "Completed"
    elif status == "Unknown":
        # Text fallback keeps parsing stable when terminals, exports, or legacy
        # task files replace status emoji with placeholder characters.
        for candidate in ("Not Started", "In Progress", "Blocked", "Completed"):
            if re.search(rf"\b{re.escape(candidate)}\b", status_raw, re.IGNORECASE):
                status = candidate
                break

    parent_raw = field_val("Parent Task")
    parent = ""
    if parent_raw:
        pm = re.match(r'T?(\d+)', parent_raw)
        if pm:
            parent = f"T{pm.group(1)}"

    subtask_ids = []
    sub_raw = field_val("Subtasks")
    if sub_raw:
        subtask_ids = [f"T{x.strip().lstrip('T')}" for x in sub_raw.split(',') if x.strip()]

    is_master = "(Master)" in title

    recurring_id = field_val("Recurring Task ID")
    if recurring_id in ('—', ''):
        recurring_id = ""

    return ScannedTask(
        id=tid,
        title=title,
        status=status,
        priority=field_val("Priority"),
        geo=field_val("Geo"),
        due=field_val("Due"),
        path=rel_path,
        created=field_val("Created"),
        completed=field_val("Completed"),
        parent=parent,
        subtask_ids=subtask_ids,
        is_master=is_master,
        recurring_id=recurring_id,
    )


def scan_tasks(window_days: int = EVENTS_WINDOW_DAYS) -> tuple[list, list, str]:
    """Scan task files to build task list and derive Recent Events.

    Returns: (active_tasks: list[ScannedTask], events: list[ScannedEvent], last_task_id: str)
    """
    tasks_dir = BRAIN_DIR / 'tasks'
    history_dir = tasks_dir / 'history'
    today = date.today()
    cutoff = today - timedelta(days=window_days)

    active_tasks = []
    events = []
    max_id = 0

    # Scan active task files
    for task_file in sorted(tasks_dir.glob('T*.md')):
        content = safe_read(task_file)
        if not content:
            continue
        rel_path = f"assistant_brain/tasks/{task_file.name}"
        task = _parse_task_frontmatter(content, rel_path)
        if not task:
            continue

        num = int(re.search(r'\d+', task.id).group())
        if num > max_id:
            max_id = num

        active_tasks.append(task)

        # Generate "Created" event if within window
        if task.created:
            created_date = _parse_date_field(task.created)
            if created_date and created_date >= cutoff:
                display_date = created_date.strftime('%a %b %d, %Y')
                raw = f"- **{display_date}**: 📋 Created [{task.id}]({rel_path}) - {task.title}"
                events.append(ScannedEvent(
                    date_str=created_date.isoformat(),
                    icon="📋",
                    description=f"📋 Created [{task.id}]({rel_path}) - {task.title}",
                    raw_line=raw
                ))

    # Scan history for recently-completed tasks
    for task_file in sorted(history_dir.rglob('T*.md')):
        content = safe_read(task_file)
        if not content:
            continue

        # Determine relative path
        rel_parts = task_file.relative_to(PROJECT_ROOT)
        rel_path = str(rel_parts).replace('\\', '/')

        task = _parse_task_frontmatter(content, rel_path)
        if not task:
            continue

        num = int(re.search(r'\d+', task.id).group())
        if num > max_id:
            max_id = num

        # Generate "Completed" event if within window
        if task.completed and task.completed != '—':
            completed_date = _parse_date_field(task.completed)
            if completed_date and completed_date >= cutoff:
                display_date = completed_date.strftime('%a %b %d, %Y')
                raw = f"- **{display_date}**: ✅ Completed [{task.id}]({rel_path}) - {task.title}"
                events.append(ScannedEvent(
                    date_str=completed_date.isoformat(),
                    icon="✅",
                    description=f"✅ Completed [{task.id}]({rel_path}) - {task.title}",
                    raw_line=raw
                ))

        # Also check Created date for recently-created history tasks
        if task.created:
            created_date = _parse_date_field(task.created)
            if created_date and created_date >= cutoff:
                display_date = created_date.strftime('%a %b %d, %Y')
                raw = f"- **{display_date}**: 📋 Created [{task.id}]({rel_path}) - {task.title}"
                events.append(ScannedEvent(
                    date_str=created_date.isoformat(),
                    icon="📋",
                    description=f"📋 Created [{task.id}]({rel_path}) - {task.title}",
                    raw_line=raw
                ))

    # Sort events by date descending
    events.sort(key=lambda e: e.date_str, reverse=True)

    last_task_id = f"T{max_id:03d}"

    return active_tasks, events, last_task_id
