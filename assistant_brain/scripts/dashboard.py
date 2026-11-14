"""BrainClaw startup script — replaces prompt-driven startup with deterministic Python."""

import sys
import re
import argparse
from datetime import datetime, date, timedelta
from dataclasses import dataclass, field
from pathlib import Path

from shared_config import (BRAIN_DIR, PROJECT_ROOT, stale_threshold, scan_tasks,
                           configure_utf8_stdio, parse_ask_line, ask_is_closed,
                           _parse_date_field)

configure_utf8_stdio()


STATUS_ICONS = {"Not Started": "📋", "In Progress": "⏳", "Blocked": "🔴"}

FLAG_MAP = {
    "China": "🇨🇳",
    "Philippines": "🇵🇭",
    "India": "🇮🇳",
    "Singapore": "🇸🇬",
    "Global": "🌐",
}


@dataclass
class Task:
    id: str
    title: str
    status: str
    priority: str
    geo: str
    due: str
    path: str
    parent: str = ""
    subtask_ids: list = field(default_factory=list)
    subtasks: list = field(default_factory=list)
    asks_out: list = field(default_factory=list)
    asks_in: list = field(default_factory=list)
    is_master: bool = False


@dataclass
class Event:
    date_str: str
    icon: str
    description: str
    raw_line: str


@dataclass
class RecurringTask:
    id: str
    name: str
    schedule: str
    last_completed: str
    last_period: str = ""
    trigger: str = "schedule"


def safe_read(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8')
    except FileNotFoundError:
        print(f"⚠️ Missing: {path.relative_to(PROJECT_ROOT)}", file=sys.stderr)
        return ""
    except UnicodeDecodeError:
        try:
            return path.read_text(encoding='utf-8-sig')
        except Exception:
            return ""


# --- Parsers ---



def _parse_date_str(raw: str):
    """Parse date from string, supporting both YYYY-MM-DD and Wkd Mon DD, YYYY formats.
    Returns (date_obj, remaining_str) or (None, raw) if no match."""
    m = re.match(r'^(\d{4}-\d{2}-\d{2})', raw)
    if m:
        try:
            return date.fromisoformat(m.group(1)), raw[len(m.group(1)):]
        except ValueError:
            pass
    m2 = re.match(r'^([A-Z][a-z]{2} [A-Z][a-z]{2} \d{1,2}, \d{4})', raw)
    if m2:
        try:
            d = datetime.strptime(m2.group(1), '%a %b %d, %Y').date()
            return d, raw[len(m2.group(1)):]
        except ValueError:
            pass
    return None, raw


def _parse_due_date(raw: str):
    """Parse a Due field value supporting both YYYY-MM-DD and Wkd Mon DD, YYYY."""
    raw = raw.strip()
    m = re.match(r'(\d{4}-\d{2}-\d{2})', raw)
    if m:
        try:
            return date.fromisoformat(m.group(1))
        except ValueError:
            pass
    m2 = re.match(r'([A-Z][a-z]{2} [A-Z][a-z]{2} \d{1,2}, \d{4})', raw)
    if m2:
        try:
            return datetime.strptime(m2.group(0), '%a %b %d, %Y').date()
        except ValueError:
            pass
    return None


def _format_ask_date(raw: str) -> str:
    """Convert date prefix to display format (Mon Jun 08, 2026)."""
    d, rest = _parse_date_str(raw)
    if d:
        return d.strftime('%a %b %d, %Y') + rest
    return raw


def parse_asks_from_file(content: str):
    asks_out = []
    asks_in = []
    lines = content.split('\n')
    section = None

    for line in lines:
        if line.strip() in ('### Owed by me', '### My Actions'):
            section = 'out'
            continue
        elif line.strip() in ('### Owed to me', '### Waiting on Others'):
            section = 'in'
            continue
        elif line.startswith('## ') or line.startswith('---'):
            if section:
                section = None
            continue

        ask = parse_ask_line(line)
        if ask is None or ask.direction != section or ask_is_closed(line):
            continue
        if section == 'out':
            target = f"{ask.person} | " if ask.person else ""
            asks_out.append(f"{_format_ask_date(ask.due)} |🎯| {target}{ask.what}")
        else:
            source = f"{ask.person} | " if ask.person else ""
            asks_in.append(f"{_format_ask_date(ask.due)} |⏳| {source}{ask.what}")

    return asks_out, asks_in


def parse_recurring_tasks(content: str):
    tasks = []
    in_yaml = False
    current = {}

    for line in content.split('\n'):
        if line.strip() == '```yaml':
            in_yaml = True
            continue
        elif line.strip() == '```' and in_yaml:
            if current:
                tasks.append(_build_recurring(current))
            break

        if not in_yaml:
            continue

        # New record (handles "  - id:" format)
        if re.match(r'^\s+-\s+id:', line):
            if current:
                tasks.append(_build_recurring(current))
            current = {}

        kv = re.match(r'^\s+-?\s*(\w+):\s+"?([^"#]+?)"?\s*(?:#.*)?$', line)
        if kv:
            current[kv.group(1)] = kv.group(2)

    return tasks


def _build_recurring(data: dict) -> RecurringTask:
    return RecurringTask(
        id=data.get('id', ''),
        name=data.get('name', ''),
        schedule=data.get('schedule', ''),
        last_completed=data.get('last_completed', ''),
        last_period=data.get('last_period', ''),
        trigger=data.get('trigger', 'schedule'),
    )


def parse_skill_frontmatter(content: str) -> str:
    lines = content.split('\n')
    if not lines or lines[0].strip() != '---':
        return ""
    for line in lines[1:]:
        if line.strip() == '---':
            break
        m = re.match(r'^name:\s*(.+)$', line)
        if m:
            return m.group(1).strip().strip('"')
    return ""


def parse_contacts(content: str) -> list:
    names = []
    for line in content.split('\n'):
        m = re.match(r'^- \*\*(.+?)\*\*', line)
        if m:
            names.append(m.group(1))
    return names


def parse_processes(content: str) -> list:
    processes = []
    for line in content.split('\n'):
        m = re.match(r'^\|\s*([^|]+?)\s*\|\s*\[', line)
        if m:
            name = m.group(1).strip()
            if name and name != 'Process':
                processes.append(name)
    return processes


# --- Business Logic ---



def check_recurring_due(recurring: list, tasks: list, today: date, recurring_ids_in_use: set = None) -> list:
    due = []
    if recurring_ids_in_use is None:
        recurring_ids_in_use = set()

    for rt in recurring:
        if getattr(rt, 'trigger', 'schedule') == 'email' or rt.id in recurring_ids_in_use:
            continue

        is_due = False
        if rt.schedule == "last week of every quarter":
            quarter_month = ((today.month - 1) // 3 + 1) * 3
            quarter_end = date(today.year, quarter_month, 1) + timedelta(days=31)
            quarter_end = quarter_end.replace(day=1) - timedelta(days=1)
            days_to_end = (quarter_end - today).days
            current_quarter = f"{today.year}-Q{(today.month - 1) // 3 + 1}"
            is_due = days_to_end <= 7 and rt.last_period < current_quarter

        elif rt.schedule == "beginning of every month":
            prev_month = (today.replace(day=1) - timedelta(days=1)).strftime('%Y-%m')
            is_due = today.day <= 7 and rt.last_period < prev_month

        if is_due:
            due.append(rt)

    return due


def compute_overdue_days(due_str: str, today: date):
    if not due_str or 'TBD' in due_str:
        return None
    due_date = _parse_due_date(due_str)
    if due_date:
        delta = (today - due_date).days
        return delta if delta > 0 else None
    return None


# --- Output Formatting ---


def is_task_stale(t, today_date):
    threshold = stale_threshold(t.priority)
    task_path = PROJECT_ROOT / t.path
    content = safe_read(task_path)
    if not content:
        return False
    last_date_str = get_last_activity_date(content)
    if not last_date_str:
        return False
    try:
        last_date = date.fromisoformat(last_date_str)
    except ValueError:
        return False
    return (today_date - last_date).days > threshold


def count_stale_tasks(tasks, today_date):
    count = 0
    for t in tasks:
        if is_task_stale(t, today_date):
            count += 1
    return count


def need_you_items(tasks, today, recurring_due) -> list:
    """Tasks that are actually stuck, and on whom.

    The old rule looked at the task's own Due and at Blocked status. Both were
    wrong as an "am I needed?" test: every Q4 delivery shares the same
    quarter-end Due, so the list missed the real blockers (6 tasks had an
    overdue ask while only 1 appeared here), and it reported a deferred
    workshop as urgent because its plan date had passed.

    An ask that is past its date is the honest signal, because it names a
    person and a piece of work. Each row says which side is late:

      mine  — I owe it, nobody gates it, do it or drop it
      theirs — they owe it; a nudge is the whole action

    A task with no overdue ask is not listed, however close its Due is.
    """
    today_date = today.date() if hasattr(today, "date") else today
    items = []

    rows = []
    for task in tasks:
        if task.parent:
            continue
        parsed = _parse_task_asks(task)
        if parsed is None:
            continue
        mine = parsed.get("owed_overdue", 0)
        theirs = parsed.get("waiting_overdue", 0)
        if not mine and not theirs:
            continue
        rows.append((-(mine + theirs), task, mine, theirs))

    for _score, task, mine, theirs in sorted(rows, key=lambda r: r[0]):
        parts = []
        if mine:
            parts.append("mine {}".format(mine))
        if theirs:
            parts.append("theirs {}".format(theirs))
        items.append("- {} — overdue: {}".format(_task_link(task), ", ".join(parts)))

    for rt in recurring_due:
        items.append("- \u26a0\ufe0f Recurring due: {} — {} (create it via TASK_WORKFLOW.md)".format(rt.id, rt.name))

    return items


def _parse_task_asks(task: Task) -> dict | None:
    """Per-task ask counts and progress, read from the task file.

    parse_task_file is imported lazily: followup imports shared_config, and a
    module-level import here would make dashboard <-> followup a cycle.
    """

    from followup import parse_task_file

    content = safe_read(PROJECT_ROOT / task.path)
    if not content:
        return None
    try:
        parsed = parse_task_file(content)
    except Exception:
        return None

    today_date = date.today()

    def due_of(ask: dict) -> date | None:
        m = re.search(r'\{Due:\s*([^}]+?)\s*\}', ask.get('date', ''))
        return _parse_date_field(m.group(1)) if m else None

    def overdue(asks) -> int:
        return sum(1 for a in asks if (d := due_of(a)) and d < today_date)

    asks_out = parsed.get('asks_out') or []
    asks_in = parsed.get('asks_in') or []

    def overdue_people(asks) -> list:
        names = []
        for a in asks:
            d = due_of(a)
            if d and d < today_date:
                person = (a.get('person') or '').strip()
                if person and person not in names:
                    names.append(person)
        return names

    # "Where did this stop?" is the timeline's last event, not the Current State
    # list: that list holds standing facts (EPD number, LDM, course dates) whose
    # checkboxes are almost never ticked, so a "0/7 steps" reading is noise. The
    # timeline is the only record that always moves.
    timeline = parsed.get('timeline_entries') or []
    # followup.py warns a timeline is not strictly newest-first, so the
    # entries are ordered here before slicing. The newest three are then
    # printed oldest-first: a reader wants the story to move forward and end
    # at where the task actually stands.
    def _when(entry):
        raw = (entry.get('date') or '').strip()
        parsed_date = _parse_date_field(raw)
        return parsed_date.isoformat() if parsed_date else raw
    ordered = sorted(timeline, key=_when)
    recent = []
    for entry in ordered[-3:]:
        recent.append({
            'date': (entry.get('date') or '').strip(),
            'tag': (entry.get('tag') or '').strip(),
            'text': (entry.get('description') or '').strip(),
        })
    last = recent[-1] if recent else {}
    last_date = last.get('date', '')
    last_text = last.get('text', '')
    last_tag = last.get('tag', '')

    return {
        'owed_rows': [
            {
                'person': (a.get('person') or '').strip(),
                'what': (a.get('what') or '').strip(),
                'due': (a.get('date') or '').strip(),
                'overdue': bool((d := due_of(a)) and d < today_date),
            }
            for a in asks_out
        ],
        'waiting_rows': [
            {
                'person': (a.get('person') or '').strip(),
                'what': (a.get('what') or '').strip(),
                'due': (a.get('date') or '').strip(),
                'overdue': bool((d := due_of(a)) and d < today_date),
            }
            for a in asks_in
        ],
        'owed_overdue': overdue(asks_out),
        'waiting_overdue': overdue(asks_in),
        'waiting_people': overdue_people(asks_in),
        'owed_first': next((a.get('what', '') for a in asks_out
                            if (d := due_of(a)) and d < today_date), ''),
        'recent': recent,
        'last_date': last_date,
        'last_tag': last_tag,
        'last_text': last_text,
    }


def task_ask_lines(task, indent="  ", width=110) -> list:
    """The task's open asks, both directions, with who owes whom.

    A timeline says what happened; it does not say who is holding the task up.
    T153 waits on David Jones, and only after that can Zhao Xiang Wang be
    chased — that relationship lives in the ask lists, not the timeline.
    """
    parsed = _parse_task_asks(task) or {}
    owed = parsed.get('owed_rows') or []
    waiting = parsed.get('waiting_rows') or []
    if not owed and not waiting:
        return []
    out = []
    for row in waiting:
        who = row['person'] or 'someone'
        text = row['what']
        if len(text) > width:
            text = text[:width - 3].rstrip() + '...'
        flag = ' [overdue]' if row['overdue'] else ''
        out.append(indent + "WAIT  " + who + ": " + text + flag)
    for row in owed:
        who = row['person'] or 'me'
        text = row['what']
        if len(text) > width:
            text = text[:width - 3].rstrip() + '...'
        flag = ' [overdue]' if row['overdue'] else ''
        out.append(indent + "MINE  " + who + ": " + text + flag)
    return out


def task_history_lines(task, indent="  ", width=150, entries=3) -> list:
    """The task's three most recent timeline entries, oldest first.

    A task id and a due date say nothing about where the work stopped. The
    timeline is the only record that moves (Current State holds standing
    facts whose boxes are rarely ticked), so each task line carries its
    last few events.
    """
    parsed = _parse_task_asks(task) or {}
    rows = parsed.get('recent') or []
    if not rows:
        return [f"{indent}(no timeline activity recorded)"]
    out = []
    for row in rows[:entries]:
        text = row['text']
        if len(text) > width:
            text = text[:width - 3].rstrip() + '...'
        tag = ('[' + row['tag'] + '] ') if row.get('tag') else ''
        out.append(f"{indent}{row['date']} {tag}{text}")
    return out


def _display_title(title: str) -> str:
    """Drop a geo suffix the surrounding heading already states.

    Every China task ends in "— China" and every one appears under
    "### 🇨🇳 China", so the suffix repeats the heading on every row.
    """
    for suffix in (" — China", " — Philippines", " — India", " — Global"):
        if title.endswith(suffix):
            return title[: -len(suffix)]
    return title


def _task_link(task: Task) -> str:
    """A task id that is always linked to its file.

    SYSTEM_PROMPT.md forbids showing a bare T###: the user cannot recall a task
    from its number, so every mention carries the title and the path.
    """
    return f"[{task.id}]({task.path}) {_display_title(task.title)}"


def format_taskboard_default(tasks, today, recurring_due=None) -> str:
    """What is on me, grouped by when it falls due.

    This is the view the user asked for when opening the assistant: the work
    that is theirs, in the order it is late — not a catalogue of every task.
    Only MY asks appear; what someone else owes me is a chase, a different
    action, and `pending` lists it.

    `--full` renders the whole inventory instead (every task, both ask
    directions, its last three events).
    """
    from shared_config import _parse_date_field

    today_date = today.date() if hasattr(today, "date") else today
    buckets = {"late": [], "today": [], "week": [], "undated": []}

    for task in tasks:
        if task.parent:
            continue
        parsed = _parse_task_asks(task) or {}
        for row in (parsed.get("owed_rows") or []):
            raw = row.get("due") or ""
            match = re.search(r"\{Due:\s*([^}]+?)\s*\}", raw)
            value = match.group(1) if match else raw
            when = _parse_date_field(value) if value else None
            entry = (task, row.get("what") or "", row.get("person") or "", when)
            if when is None:
                buckets["undated"].append(entry)
                continue
            delta = (when - today_date).days
            if delta < 0:
                buckets["late"].append(entry)
            elif delta == 0:
                buckets["today"].append(entry)
            elif delta <= 7:
                buckets["week"].append(entry)

    buckets["late"].sort(key=lambda e: e[3])
    buckets["week"].sort(key=lambda e: e[3])

    total = sum(len(v) for v in buckets.values())
    head = "## Today \u2014 {} | {} things on me".format(today_date.strftime("%a %b %d, %Y"), total)
    out = [head, ""]

    def render(label, rows, show_date):
        if not rows:
            return
        out.append("### {} ({})".format(label, len(rows)))
        for task, what, person, when in rows:
            line = "- " + _task_link(task)
            if person:
                line += " — " + person
            out.append(line)
            # The history is what makes the line actionable: without it the
            # reader sees a task name and an instruction, and has to open the
            # file to learn what happened. Two entries are enough to place it.
            for hist_line in task_history_lines(task, indent="    ", entries=2, width=130):
                out.append(hist_line)
            body = what
            if len(body) > 150:
                body = body[:147].rstrip() + "..."
            if show_date and when:
                body += "  [due " + when.strftime("%a %b %d") + "]"
            out.append("    -> " + body)
        out.append("")

    render("\U0001F534 Late", buckets["late"], True)
    render("\U0001F4C5 Today", buckets["today"], False)
    render("\U0001F5D3 This week", buckets["week"], True)
    render("\u2753 No date", buckets["undated"], False)

    if not total:
        out.append("Nothing with my name on it. `pending` lists what others owe me.")
        out.append("")

    out.append("---")
    out.append("")
    out.append("\U0001F4A1 `taskboard --full` for every task \u00b7 `pending` for what others owe")
    return "\n".join(out)


def run_recurring(today):
    """Scheduled work that has come due.

    Split out of startup deliberately: a missed monthly report happened because
    the due check was tied to one command nobody was obliged to run.
    """
    tasks, _, _, recurring_ids_in_use = load_tasks_with_asks()
    content = safe_read(BRAIN_DIR / "recurring_tasks.md")
    recurring = parse_recurring_tasks(content) if content else []
    due = check_recurring_due(recurring, tasks, today.date(), recurring_ids_in_use)

    if not due:
        print("## Recurring: nothing due ({} defined)".format(len(recurring)))
        return

    print("## \u26a0\ufe0f Recurring due ({} of {})".format(len(due), len(recurring)))
    print("")
    for rt in due:
        print("- **{}** \u2014 {}".format(rt.id, rt.name))
        print("  last_completed: {} \u00b7 schedule: {}".format(rt.last_completed or "-", rt.schedule))
        print("  \u2192 create it via TASK_WORKFLOW.md")


def format_inventory(tasks, skills, processes_grouped, contacts, today, recurring_due, events=None,
                     compact=False, show_asks=False):
    """The full listing: every active task, grouped by geo then priority.

    This is the "take stock of everything" view. It is deliberately NOT what
    runs at startup: injecting a 33-line snapshot into the conversation makes
    the agent answer from stale data after any task file changes. Retrieve this
    on demand instead.
    """
    date_str = today.strftime('%A %b %d, %Y %H:%M')
    lines = []

    user_name = "User"
    profile_path = BRAIN_DIR / "profile.md"
    if profile_path.exists():
        m = re.search(r"^Name:\s*(.+)$", profile_path.read_text(encoding="utf-8"), re.MULTILINE)
        if m:
            user_name = m.group(1).strip()

    lines.append(f"## ✅ Ready | {date_str} | {user_name}")
    lines.append("")

    # "Need you" first: it answers "does anything need me now?" before any
    # static inventory does. An empty list renders nothing at all.
    needs = need_you_items(tasks, today, recurring_due)
    if needs:
        lines.append(f"### 🎯 Needs you ({len(needs)})")
        lines.extend(needs)
        lines.append("")
        lines.append("---")
        lines.append("")

    # Static inventory (Skills / Processes / Contacts) is deliberately NOT
    # printed: it is identical on every run and says nothing about what to
    # do next. `processes` lists them on request.

    # The script does NOT decide what to do first. Every attempt at it was
    # wrong for the same reason (Due is a quarter boundary shared by every Q4
    # delivery; dates scraped out of prose are written half a dozen ways), and
    # a wrong order is worse than none because it has to be double-checked.
    # The facts are printed; the ordering is the reader's call.

        lines.append("")

    # Counts, but only the ones that name a next action. The old line mixed
    # four numbers with no owner: "18 owed / 23 waiting" told nobody what to
    # do. What matters is how many are already late and where to look.
    late_mine = 0
    late_theirs = 0
    for t in tasks:
        if t.parent:
            continue
        parsed = _parse_task_asks(t) or {}
        late_mine += parsed.get("owed_overdue", 0)
        late_theirs += parsed.get("waiting_overdue", 0)
    overdue_asks = late_mine + late_theirs

    head = "Tasks: {}".format(len(tasks))
    if overdue_asks:
        head += " · {} asks late ({} mine, {} theirs)".format(overdue_asks, late_mine, late_theirs)
    else:
        head += " · nothing late"
    lines.append(head)
    if overdue_asks:
        lines.append("⚠️ `pending` lists every open ask by task")

    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("---")
    lines.append("")

    # Recent events are deliberately NOT printed: the email sync summary
    # already reports what arrived, and `events` renders the list on request.

    # Group by country
    geo_groups = {}
    for t in tasks:
        if t.parent:
            continue
        geo = t.geo or "Other"
        geo_groups.setdefault(geo, []).append(t)

    # Sort countries by count descending, then alphabetical
    sorted_geos = sorted(geo_groups.keys(), key=lambda g: (-len(geo_groups[g]), g))

    for geo in sorted_geos:
        flag = FLAG_MAP.get(geo, "🌐")
        geo_tasks = geo_groups[geo]

        # Pre-filter tasks for compact mode
        filtered_geo_tasks = []
        for t in geo_tasks:
            is_overdue = bool(compute_overdue_days(t.due, today.date()))
            is_stale = is_task_stale(t, today.date())
            is_p1 = (t.priority == "P1")

            # Check subtasks
            has_urgent_subtask = False
            for sub in t.subtasks:
                sub_overdue = bool(compute_overdue_days(sub.due, today.date()))
                sub_stale = is_task_stale(sub, today.date())
                sub_p1 = (sub.priority == "P1")
                if sub_overdue or sub_stale or sub_p1:
                    has_urgent_subtask = True

            if not compact or is_overdue or is_stale or is_p1 or has_urgent_subtask:
                filtered_geo_tasks.append(t)

        if not filtered_geo_tasks:
            continue

        total_master = len(filtered_geo_tasks)
        total_subtasks = sum(len(t.subtasks) for t in filtered_geo_tasks)
        total_geo_tasks = total_master + total_subtasks
        if total_subtasks > 0:
            lines.append(f"### {flag} {geo} ({total_geo_tasks}: {total_master} master · {total_subtasks} subtasks)")
        else:
            lines.append(f"### {flag} {geo} ({total_master})")
        lines.append("")

        # Group by priority
        prio_groups = {}
        for t in filtered_geo_tasks:
            p = t.priority or "P3"
            prio_groups.setdefault(p, []).append(t)

        for prio in sorted(prio_groups.keys()):
            prio_tasks = prio_groups[prio]
            lines.append(f"**{prio} · {len(prio_tasks)}**")

            for t in prio_tasks:
                task_line = format_task_line(t, today.date())
                lines.append(task_line)

                # Asks: counts by default, full lines with --full. Every open
                # ask under every task was the largest block of the output and
                # duplicated what `pending` and `status T###` exist to show.
                if show_asks:
                    for hist_line in task_history_lines(t, indent="  ", entries=3):
                        lines.append(hist_line)
                    for ask in t.asks_out:
                        lines.append(f"  - {ask}")
                    for ask in t.asks_in:
                        lines.append(f"  - {ask}")
                        lines.append(f"  - {ask}")
                else:
                    for hist_line in task_history_lines(t, indent="  ", entries=3):
                        lines.append(hist_line)
                    for ask_line in task_ask_lines(t, indent="  "):
                        lines.append(ask_line)
                if not t.asks_in and not t.asks_out and not t.subtasks:
                    lines.append("  - ⚠️ **no pending** — add an active item to `Waiting on Others`")

                # Subtasks
                for sub in t.subtasks:
                    sub_overdue = bool(compute_overdue_days(sub.due, today.date()))
                    sub_stale = is_task_stale(sub, today.date())
                    sub_p1 = (sub.priority == "P1")

                    if compact and not (sub_overdue or sub_p1):
                        continue

                    sub_line = format_task_line(sub, today.date(), indent="  ")
                    lines.append(sub_line)
                    if show_asks:
                        for ask in sub.asks_out:
                            lines.append(f"    - {ask}")
                        for ask in sub.asks_in:
                            lines.append(f"    - {ask}")
                    else:
                        for hist_line in task_history_lines(sub, indent="    ", entries=2):
                            lines.append(hist_line)
                    for ask_line in task_ask_lines(t, indent="  "):
                        lines.append(ask_line)
                    if not sub.asks_in and not sub.asks_out:
                        lines.append("    - ⚠️ **no pending** — add an active item to `Waiting on Others`")

            lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("💡 `pending` · `pending T154` · `status T###` · `events` · `recurring`")

    return '\n'.join(lines)


def format_task_line(task: Task, today: date, indent: str = "") -> str:
    icon = STATUS_ICONS.get(task.status, "📋")
    master_suffix = " (Master)" if task.is_master and "(Master)" not in task.title else ""
    prefix = "↳ " if task.parent else ""

    overdue = compute_overdue_days(task.due, today)
    if overdue:
        due_dt = _parse_due_date(task.due)
        if due_dt:
            due_str = f"— was due {due_dt.strftime('%a %b %d, %Y')} (**{overdue}d overdue**)"
        else:
            due_str = f"— was due {task.due} (**{overdue}d overdue**)"
    elif task.due and 'TBD' not in task.due:
        due_dt = _parse_due_date(task.due)
        due_str = f"— Due {due_dt.strftime('%a %b %d, %Y')}" if due_dt else f"— Due {task.due}"
    elif task.due:
        due_str = f"— Due {task.due}"
    else:
        due_str = ""

    # The group heading already says which geo this is, so a title ending in
    # "— China" repeats it on every row.
    title = _display_title(task.title)
    return f"{indent}- {prefix}{icon} [{task.id}]({task.path}) {title}{master_suffix} {due_str}".rstrip()


# --- Pending Views Formatting ---

def _collect_asks_by_task(tasks, direction):
    """Group asks by task. direction: 'out' or 'in'."""
    grouped = []
    for t in tasks:
        asks = list(t.asks_out if direction == 'out' else t.asks_in)
        for sub in t.subtasks:
            asks.extend(sub.asks_out if direction == 'out' else sub.asks_in)
        if asks:
            grouped.append((t, asks))
    return grouped


def _ask_due_date(ask_text: str):
    """The due date inside a rendered ask line, or None.

    Ask lines are rendered as "<date> |🎯| <what>" (or |⏳|), where <date>
    is either a real date or TBD. Only a real date can be compared with today.
    """
    head = str(ask_text).split('|')[0].strip()
    parsed, _ = _parse_date_str(head)
    return parsed


def _render_ask_section(lines, grouped, arrow, count, today=None):
    """Render asks grouped by task, overdue ones first and marked.

    Before this, every ask printed in file order and the reader had to compare
    each date against today by eye. "Which of these is late?" is the question
    the list exists to answer, so the answer is now part of the line.
    """
    if not grouped:
        lines.append("(none)")
        return

    today_date = None
    if today is not None:
        today_date = today.date() if hasattr(today, 'date') else today

    overdue, later = [], []
    for t, asks in grouped:
        od, lt = [], []
        for ask in asks:
            d = _ask_due_date(ask)
            if today_date and d and d < today_date:
                od.append((ask, (today_date - d).days))
            else:
                lt.append(ask)
        if od:
            overdue.append((t, od))
        if lt:
            later.append((t, lt))

    def render(rows, mark_overdue):
        for t, asks in rows:
            lines.append(f"- [{t.id}]({t.path}) {t.title}")
            for item in asks:
                if mark_overdue:
                    ask, days = item
                    lines.append(f"  - ⚠️ **{days}d overdue** — {ask}")
                else:
                    lines.append(f"  - {item}")

    if overdue:
        n = sum(len(a) for _, a in overdue)
        lines.append(f"### 🔴 Overdue ({n})")
        lines.append("")
        render(overdue, True)
        lines.append("")

    if later:
        if overdue:
            lines.append("### ⏳ Not yet due")
            lines.append("")
        render(later, False)
    lines.append("")


def _count_stale_tasks(tasks, today):
    """Count tasks whose last ask-in date exceeds their stale threshold."""
    today_date = today.date() if hasattr(today, 'date') else today
    count = 0
    for t in tasks:
        asks = list(t.asks_in)
        for sub in t.subtasks:
            asks.extend(sub.asks_in)
        if not asks:
            continue
        oldest = asks[0]
        ask_date, _ = _parse_date_str(oldest)
        if ask_date:
            try:
                days = (today_date - ask_date).days
                threshold = stale_threshold(t.priority)
                if days > threshold:
                    count += 1
            except ValueError:
                pass
    return count


def format_pending_all(tasks, today, only_task=None):
    """Every open ask, grouped by task, with both directions in one block.

    The two directions are two ends of one chain, so separating them hid the
    thing that matters: T154's "apply for 20 trainer slots" cannot start until
    Zhao Xiang Wang sends the nomination list, and both lines belong to the
    same task. Read apart, the list looked like 18 things to do; read together,
    it shows which of them are waiting on the other line above them.
    """
    date_str = today.strftime('%a %b %d, %Y')
    today_date = today.date() if hasattr(today, 'date') else today
    title = (f"## Pending — {only_task.upper()} | {date_str}"
             if only_task else f"## Pending | {date_str}")
    lines = [title, ""]

    if only_task:
        wanted = only_task.strip().upper()
        tasks = [t for t in tasks
                 if t.id.upper() == wanted or t.id.upper().lstrip('T') == wanted.lstrip('T')]

    by_task = {}
    for t in tasks:
        rows = []
        for ask in t.asks_out:
            rows.append(('out', ask))
        for ask in t.asks_in:
            rows.append(('in', ask))
        if rows:
            by_task[t.id] = (t, rows)

    def sort_key(tid):
        _, rows = by_task[tid]
        overdue = 0
        for _, ask in rows:
            d = _ask_due_date(ask)
            if d and d < today_date:
                overdue += 1
        return (-overdue, tid)

    total_out = sum(1 for tid in by_task for k, _ in by_task[tid][1] if k == 'out')
    total_in = sum(1 for tid in by_task for k, _ in by_task[tid][1] if k == 'in')
    lines.append(f"{len(by_task)} tasks · {total_out} owed by me · {total_in} waiting on others")
    lines.append("")

    if not by_task:
        if only_task:
            lines.append(f"no open asks on {only_task.upper()} (or no such active task)")
        else:
            lines.append("(no open asks)")
        return '\n'.join(lines)

    for tid in sorted(by_task, key=sort_key):
        t, rows = by_task[tid]
        late = []
        for kind, ask in rows:
            d = _ask_due_date(ask)
            if d and d < today_date:
                late.append((today_date - d).days)
        head = f"- [{t.id}]({t.path}) {t.title}"
        if late:
            head += f"  — {max(late)}d overdue"
        lines.append(head)
        for kind, ask in rows:
            mark = '🎯' if kind == 'out' else '⏳'
            d = _ask_due_date(ask)
            flag = ''
            if d and d < today_date:
                flag = f"⚠️ {(today_date - d).days}d — "
            body = ask.replace('|🎯| ', '').replace('|⏳| ', '')
            lines.append(f"  {mark} {flag}{body}")
        lines.append("")

    return '\n'.join(lines)


def format_pending_out(tasks, today):
    lines = []
    date_str = today.strftime('%a %b %d, %Y')
    grouped = _collect_asks_by_task(tasks, 'out')
    count = sum(len(asks) for _, asks in grouped)

    lines.append(f"## 🎯 My Actions ({count}) | {date_str}")
    lines.append("")
    _render_ask_section(lines, grouped, "🎯", count, today)

    return '\n'.join(lines)


def format_pending_in(tasks, today):
    lines = []
    date_str = today.strftime('%a %b %d, %Y')
    grouped = _collect_asks_by_task(tasks, 'in')
    count = sum(len(asks) for _, asks in grouped)

    lines.append(f"## ⏳ Waiting on Others ({count}) | {date_str}")
    lines.append("")
    _render_ask_section(lines, grouped, "⏳", count, today)

    stale_count = _count_stale_tasks(tasks, today)
    if stale_count:
        lines.append(f"💡 {stale_count} task(s) past follow-up threshold — say \"follow up\" to draft chase emails.")
        lines.append("")

    return '\n'.join(lines)


# --- Shared Data Loading ---

def load_tasks_with_asks():
    scanned_tasks, scanned_events, last_task_id = scan_tasks()

    # Convert ScannedTask → local Task dataclass
    tasks = []
    for st in scanned_tasks:
        t = Task(
            id=st.id,
            title=st.title,
            status=st.status,
            priority=st.priority,
            geo=st.geo,
            due=st.due,
            path=st.path,
            parent=st.parent,
            subtask_ids=st.subtask_ids,
            is_master=st.is_master,
        )
        tasks.append(t)

    # Convert ScannedEvent → local Event dataclass
    events = [Event(
        date_str=se.date_str, icon=se.icon,
        description=se.description, raw_line=se.raw_line
    ) for se in scanned_events]

    # Extract pending asks
    for task in tasks:
        task_file = PROJECT_ROOT / task.path
        if task_file.exists():
            content = safe_read(task_file)
            if content:
                task.asks_out, task.asks_in = parse_asks_from_file(content)

    # Link subtasks to parents
    task_map = {t.id: t for t in tasks}
    for t in tasks:
        if t.parent and t.parent in task_map:
            parent = task_map[t.parent]
            parent.subtasks.append(t)
        elif t.parent:
            t.parent = ""  # Parent archived/closed -> promote to standalone master task

    # Collect recurring IDs from scanned tasks for recurring-due check
    recurring_ids_in_use = {st.recurring_id for st in scanned_tasks if st.recurring_id}

    return tasks, events, last_task_id, recurring_ids_in_use


# --- Events View ---

EVENT_FILTERS = {
    'all': None,
    'created': '📋',
    'closed': '✅',
    'blocked': '🔴',
}


def format_events(events, filter_name, today):
    lines = []
    date_str = today.strftime('%a %b %d, %Y')
    icon_filter = EVENT_FILTERS.get(filter_name)

    if icon_filter:
        filtered = [ev for ev in events if ev.description.startswith(icon_filter)]
    else:
        filtered = events

    label = filter_name.capitalize() if filter_name != 'all' else 'All'
    lines.append(f"## Recent Events — {label} ({len(filtered)}) | {date_str}")
    lines.append("")

    if not filtered:
        lines.append("(none)")
    else:
        for ev in filtered:
            fixed_line = re.sub(
                r'\]\(\./(.+?)\)',
                r'](assistant_brain/tasks/\1)',
                ev.raw_line
            )
            lines.append(fixed_line)

    lines.append("")
    lines.append("Filters: `all` · `created` · `closed` · `blocked`")

    return '\n'.join(lines)


def run_events(filter_name, today):
    _, events, _, _ = load_tasks_with_asks()  # last_task_id, recurring_ids unused

    if filter_name not in EVENT_FILTERS:
        print(f"Unknown filter: {filter_name}. Use: all, created, closed, blocked", file=sys.stderr)
        filter_name = 'all'

    print(format_events(events, filter_name, today))


# --- Digest ---


def parse_timeline_from_file(content: str) -> list:
    entries = []
    in_timeline = False
    for line in content.split('\n'):
        if line.strip() == '## Timeline':
            in_timeline = True
            continue
        if in_timeline and (line.startswith('## ') or line.strip() == '---'):
            break
        if in_timeline:
            # Match ISO format: - **2026-06-10** [tag]: desc
            m = re.match(r'^- \*\*(\d{4}-\d{2}-\d{2})\*\*\s*\[(.+?)\]:?\s*(.+)$', line)
            if m:
                entries.append({"date": m.group(1), "tag": m.group(2), "desc": m.group(3)})
                continue
            # Match new format: - **Mon Jun 09, 2026** [tag]: desc
            m2 = re.match(r'^- \*\*([A-Z][a-z]{2} [A-Z][a-z]{2} \d{1,2}, \d{4})(?:[^*]*)\*\*\s*\[(.+?)\]:?\s*(.+)$', line)
            if m2:
                try:
                    d = datetime.strptime(m2.group(1), '%a %b %d, %Y').date()
                    entries.append({"date": d.isoformat(), "tag": m2.group(2), "desc": m2.group(3)})
                except ValueError:
                    pass
    return entries


def get_last_activity_date(content: str) -> str | None:
    entries = parse_timeline_from_file(content)
    return entries[-1]["date"] if entries else None


def format_digest(tasks, events, today, days=7, since_date=None):
    if since_date:
        start_date = since_date
    else:
        start_date = today.date() - timedelta(days=days)
    end_date = today.date()

    lines = []
    lines.append(f"📊 Weekly Digest: {start_date.strftime('%a %b %d, %Y')} → {end_date.strftime('%a %b %d, %Y')}")
    lines.append("")

    # Categorize events in window
    completed = []
    created = []
    blocked = []
    for ev in events:
        try:
            ev_date = date.fromisoformat(ev.date_str)
        except ValueError:
            continue
        if ev_date < start_date or ev_date > end_date:
            continue
        if '✅' in ev.description:
            completed.append(ev)
        elif '📋' in ev.description:
            created.append(ev)
        elif '🔴' in ev.description:
            blocked.append(ev)

    # Scan task files for timeline activity in window
    key_activity = []
    stale_tasks = []
    upcoming = []
    asks_waiting = []

    all_tasks_flat = tasks
    for t in all_tasks_flat:
        task_file = PROJECT_ROOT / t.path
        if not task_file.exists():
            continue
        content = safe_read(task_file)
        if not content:
            continue

        # Timeline entries in window
        timeline = parse_timeline_from_file(content)
        for entry in timeline:
            try:
                entry_date = date.fromisoformat(entry["date"])
            except ValueError:
                continue
            if start_date <= entry_date <= end_date:
                tag = entry["tag"].lower()
                if tag in ("email-out", "email-in", "decision", "milestone", "delivery", "po issued"):
                    key_activity.append(f"{t.id}: [{entry['tag']}] {entry['desc'][:80]}")

        # Stale detection
        last_date_str = get_last_activity_date(content)
        if last_date_str:
            try:
                last_date = date.fromisoformat(last_date_str)
                priority = t.priority or "P3"
                threshold = stale_threshold(priority)
                days_inactive = (end_date - last_date).days
                if days_inactive > threshold:
                    stale_tasks.append((t, days_inactive, priority))
            except ValueError:
                pass

        # Due dates in next 7 days
        if t.due and 'TBD' not in t.due:
            due_date = _parse_due_date(t.due)
            if due_date and end_date < due_date <= end_date + timedelta(days=7):
                upcoming.append((t, due_date))

        # Asks stats
        asks_out, asks_in = parse_asks_from_file(content)
        for ask in asks_in:
            ask_date, _ = _parse_date_str(ask)
            if ask_date:
                try:
                    days_waiting = (end_date - ask_date).days
                    person_m = re.search(r'⏳ (.+?): (.+)$', ask)
                    if person_m:
                        asks_waiting.append({
                            "task": t.id,
                            "person": person_m.group(1),
                            "what": person_m.group(2)[:50],
                            "days": days_waiting,
                        })
                except ValueError:
                    pass

    # Sort asks by days waiting descending
    asks_waiting.sort(key=lambda x: -x["days"])

    # --- Summary ---
    lines.append("━━━ Summary ━━━")
    lines.append(f"• Tasks completed: {len(completed)}  |  Tasks created: {len(created)}  |  Active: {len(all_tasks_flat)}")
    if stale_tasks:
        lines.append(f"• Stale tasks: {len(stale_tasks)} (need follow-up)")
    if asks_waiting:
        lines.append(f"• Pending asks (owed to me): {len(asks_waiting)}")
    lines.append("")

    # --- Completed ---
    if completed:
        lines.append(f"━━━ Completed ({len(completed)}) ━━━")
        for ev in completed:
            fixed = re.sub(r'\]\(\./(.+?)\)', r'](assistant_brain/tasks/\1)', ev.raw_line)
            lines.append(fixed)
        lines.append("")

    # --- Key Activity ---
    if key_activity:
        lines.append(f"━━━ Key Activity ({len(key_activity)}) ━━━")
        for act in key_activity[:15]:
            lines.append(f"• {act}")
        if len(key_activity) > 15:
            lines.append(f"  ... +{len(key_activity) - 15} more")
        lines.append("")

    # --- Created ---
    if created:
        lines.append(f"━━━ Created ({len(created)}) ━━━")
        for ev in created:
            fixed = re.sub(r'\]\(\./(.+?)\)', r'](assistant_brain/tasks/\1)', ev.raw_line)
            lines.append(fixed)
        lines.append("")

    # --- Attention Needed ---
    if stale_tasks:
        lines.append(f"━━━ Attention Needed ({len(stale_tasks)}) ━━━")
        stale_tasks.sort(key=lambda x: ({"P1": 0, "P2": 1, "P3": 2}.get(x[2], 9), -x[1]))
        for t, days_inactive, prio in stale_tasks[:10]:
            lines.append(f"⚠️ [{t.id}]({t.path}) {t.title} — {prio}, {days_inactive}d no activity")
        if len(stale_tasks) > 10:
            lines.append(f"  ... +{len(stale_tasks) - 10} more")
        lines.append("")

    # --- Upcoming ---
    if upcoming:
        upcoming.sort(key=lambda x: x[1])
        lines.append("━━━ Upcoming (Next 7 Days) ━━━")
        for t, due_date in upcoming:
            lines.append(f"• [{t.id}]({t.path}): Due {due_date.strftime('%a %b %d, %Y')} ({t.title})")
        lines.append("")

    # --- Asks Status ---
    if asks_waiting:
        lines.append(f"━━━ Pending Asks — Owed to Me ({len(asks_waiting)}) ━━━")
        for aw in asks_waiting[:8]:
            lines.append(f"• {aw['task']} ⏳ {aw['person']}: {aw['what']} ({aw['days']}d)")
        if len(asks_waiting) > 8:
            lines.append(f"  ... +{len(asks_waiting) - 8} more")
        lines.append("")

    return '\n'.join(lines)


def run_digest(args, today):
    tasks, events, _, _ = load_tasks_with_asks()  # last_task_id, recurring_ids unused

    since_date = None
    if args.since:
        try:
            since_date = date.fromisoformat(args.since)
        except ValueError:
            print(f"Invalid date format: {args.since}. Use YYYY-MM-DD.", file=sys.stderr)
            sys.exit(1)

    print(format_digest(tasks, events, today, days=args.days, since_date=since_date))


# --- Timesheet ---

PRIORITY_MULTIPLIER = {"P1": 1.5, "P2": 1.0, "P3": 0.7}


def extract_epd(content: str) -> str:
    m = re.search(r'^\*\*EPD:\*\*\s*(.+)$', content, re.MULTILINE)
    if m:
        val = m.group(1).strip()
        return val if val != '—' else ''
    return ''


def extract_category(content: str) -> str:
    m = re.search(r'^\*\*Category:\*\*\s*(.+)$', content, re.MULTILINE)
    return m.group(1).strip() if m else 'Other'


TIMESHEET_CATEGORIES = [
    ("Certification/Campaigns", [
        "voucher", "certification", "exam", "retake", "bootcamp",
        "cloud practitioner", "az-900", "ai-900", "ai900", "rhcsa",
        "digital leader", "ai practitioner", "genai",
    ]),
    ("Quarterly Planning", [
        "training calendar", "training collection", "procurement strategy",
        "q2 planning", "q3 planning", "q4 planning",
    ]),
    ("Governance & Stakeholder Management", [
        "bur review", "bur ", "highlights submission", "investment outcomes",
        "roi justification", "nominations",
    ]),
    ("LRT Activities", [
        "l&k", "lrt", "learning report",
    ]),
    ("EPD", [
        "epd",
    ]),
]


def classify_timesheet_category(title: str, content: str) -> str:
    title_lower = title.lower()
    for category, keywords in TIMESHEET_CATEGORIES:
        for kw in keywords:
            if kw in title_lower:
                return category
    return "Others"


def count_activities_in_window(content: str, start_date: date, end_date: date) -> int:
    entries = parse_timeline_from_file(content)
    count = 0
    for entry in entries:
        try:
            entry_date = date.fromisoformat(entry["date"])
        except ValueError:
            continue
        if start_date <= entry_date <= end_date:
            count += 1
    return count


def extract_priority(content: str) -> str:
    m = re.search(r'^\*\*Priority:\*\*\s*(.+)$', content, re.MULTILINE)
    return m.group(1).strip() if m else 'P3'


def extract_geo(content: str) -> str:
    m = re.search(r'^\*\*Geo:\*\*\s*(.+)$', content, re.MULTILINE)
    return m.group(1).strip() if m else 'Global'


def extract_task_id_title(content: str) -> tuple:
    m = re.match(r'^#\s+T(\d+):\s*(.+)$', content, re.MULTILINE)
    if m:
        return f"T{m.group(1)}", m.group(2).strip()
    return "", ""


def load_history_tasks_in_window(start_date, end_date):
    """Scan history/ for tasks with timeline activity within the date window."""
    history_dir = BRAIN_DIR / 'tasks' / 'history'
    results = []
    for quarter_dir in sorted(history_dir.iterdir()):
        if not quarter_dir.is_dir():
            continue
        for task_file in sorted(quarter_dir.glob('T*.md')):
            content = safe_read(task_file)
            if not content:
                continue
            activity_count = count_activities_in_window(content, start_date, end_date)
            if activity_count == 0:
                continue
            task_id, title = extract_task_id_title(content)
            if not task_id:
                continue
            rel_path = str(task_file.relative_to(PROJECT_ROOT)).replace('\\', '/')
            t = Task(
                id=task_id,
                title=title,
                status="Completed",
                priority=extract_priority(content),
                geo=extract_geo(content),
                due="",
                path=rel_path,
            )
            results.append((t, content, activity_count))
    return results


def format_timesheet(tasks, today, days=7, since_date=None, total_hours=40.0, history_entries=None):
    if since_date:
        start_date = since_date
    else:
        start_date = today.date() - timedelta(days=days)
    end_date = today.date()

    task_weights = []
    for t in tasks:
        if t.parent:
            continue
        task_file = PROJECT_ROOT / t.path
        content = safe_read(task_file)
        if not content:
            continue

        activity_count = count_activities_in_window(content, start_date, end_date)
        if activity_count == 0:
            continue

        priority = t.priority or "P3"
        multiplier = PRIORITY_MULTIPLIER.get(priority, 1.0)
        weight = activity_count * multiplier
        epd = extract_epd(content)
        category = classify_timesheet_category(t.title, content)

        task_weights.append({
            "task": t,
            "weight": weight,
            "epd": epd,
            "category": category,
            "activity_count": activity_count,
        })

    # Include history tasks
    if history_entries:
        for t, content, activity_count in history_entries:
            priority = t.priority or "P3"
            multiplier = PRIORITY_MULTIPLIER.get(priority, 1.0)
            weight = activity_count * multiplier
            epd = extract_epd(content)
            category = classify_timesheet_category(t.title, content)
            task_weights.append({
                "task": t,
                "weight": weight,
                "epd": epd,
                "category": category,
                "activity_count": activity_count,
            })

    if not task_weights:
        return f"📊 Timesheet: {start_date.strftime('%a %b %d, %Y')} → {end_date.strftime('%a %b %d, %Y')} | {total_hours}h\n\n(No activity in window)"

    total_weight = sum(tw["weight"] for tw in task_weights)

    # Round to the nearest half hour, but never round a task that HAS activity
    # down to zero. Python's round() uses banker's rounding, so a raw 0.25
    # became round(0.5)/2 == 0.0 and the task appeared in the timesheet with
    # no hours at all. 0.25 is the only value that trips this (0.75 -> 1.0,
    # 1.25 -> 1.5), so the floor of 0.5 keeps the list honest without
    # inflating the total: the adjustment loop below takes the surplus back
    # from the largest allocation.
    for tw in task_weights:
        raw_hours = (tw["weight"] / total_weight) * total_hours
        tw["hours"] = max(0.5, round(raw_hours * 2) / 2)

    # Adjust rounding remainder
    allocated = sum(tw["hours"] for tw in task_weights)
    diff = total_hours - allocated
    if diff != 0:
        task_weights.sort(key=lambda x: x["weight"], reverse=True)
        step = 0.5 if diff > 0 else -0.5
        i = 0
        while abs(diff) >= 0.25 and i < len(task_weights):
            task_weights[i]["hours"] += step
            diff -= step
            i += 1

    # Group by category → geo
    cat_groups = {}
    for tw in task_weights:
        cat = tw["category"]
        geo = tw["task"].geo or "Global"
        cat_groups.setdefault(cat, {}).setdefault(geo, []).append(tw)

    lines = []
    lines.append(f"## 📊 Timesheet: {start_date.strftime('%a %b %d, %Y')} → {end_date.strftime('%a %b %d, %Y')} | {total_hours}h")
    lines.append("")

    for cat in sorted(cat_groups.keys(), key=lambda c: -sum(
        tw["hours"] for geo in cat_groups[c].values() for tw in geo
    )):
        cat_total = sum(tw["hours"] for geo in cat_groups[cat].values() for tw in geo)
        lines.append(f"### {cat} ({cat_total:.1f}h)")
        lines.append("")

        for geo in sorted(cat_groups[cat].keys(), key=lambda g: -sum(
            tw["hours"] for tw in cat_groups[cat][g]
        )):
            flag = FLAG_MAP.get(geo, "🌐")
            geo_total = sum(tw["hours"] for tw in cat_groups[cat][geo])
            lines.append(f"**{flag} {geo}** ({geo_total:.1f}h)")

            for tw in sorted(cat_groups[cat][geo], key=lambda x: -x["hours"]):
                epd_display = f"`{tw['epd']}`" if tw['epd'] else "—"
                lines.append(f"- {tw['task'].id} {tw['task'].title} — **{tw['hours']:.1f}h** · {epd_display}")

            lines.append("")

    return '\n'.join(lines)


def run_timesheet(args, today):
    tasks, _, _, _ = load_tasks_with_asks()  # last_task_id, recurring_ids unused

    since_date = None
    if args.since:
        try:
            since_date = date.fromisoformat(args.since)
        except ValueError:
            print(f"Invalid date format: {args.since}. Use YYYY-MM-DD.", file=sys.stderr)
            sys.exit(1)

    # Determine window for history scan
    if since_date:
        start_date = since_date
    else:
        start_date = today.date() - timedelta(days=args.days)
    end_date = today.date()

    # Load completed tasks from history/ with activity in window
    history_entries = load_history_tasks_in_window(start_date, end_date)

    total_hours = getattr(args, 'hours', 40.0)
    print(format_timesheet(tasks, today, days=args.days, since_date=since_date, total_hours=total_hours, history_entries=history_entries))


# --- Main ---

def run_processes(today):
    readme_path = BRAIN_DIR / 'process' / 'README.md'
    content = safe_read(readme_path)
    if not content:
        print("⚠️ No process index found.", file=sys.stderr)
        return

    geo_groups = {}
    current_geo = "Global"
    for line in content.split('\n'):
        hdr_m = re.match(r'^##\s+(.+)$', line)
        if hdr_m:
            current_geo = hdr_m.group(1).strip()
            continue
        row_m = re.match(r'^\|\s*([^|]+?)\s*\|\s*\[', line)
        if row_m:
            name = row_m.group(1).strip()
            if name and name != 'Process':
                geo_groups.setdefault(current_geo, []).append(name)

    date_str = today.strftime('%a %b %d, %Y')
    print(f"## 🔄 Processes by Geography | {date_str}")
    print("")
    
    for geo in sorted(geo_groups.keys()):
        flag = FLAG_MAP.get(geo, "🌐")
        print(f"{flag} **{geo}** ({len(geo_groups[geo])}):")
        for proc in sorted(geo_groups[geo]):
            print(f"- {proc}")
        print("")


def main():
    parser = argparse.ArgumentParser(description='BrainClaw task dashboard')
    parser.add_argument('command', nargs='?', default='startup',
                        choices=['startup', 'pending', 'taskboard',
                                 'events', 'digest', 'timesheet', 'processes', 'recurring'],
                        help='Command to run (default: startup)')
    parser.add_argument('filter', nargs='?', default='all',
                        help='Filter for events command: all, created, closed, blocked')
    parser.add_argument('--full', action='store_true',
                        help='Startup: list every open ask and every recent event, not counts')
    parser.add_argument('--days', type=int, default=7,
                        help='Number of days to cover for digest (default: 7)')
    parser.add_argument('--since', type=str, default=None,
                        help='Start date for digest/timesheet (YYYY-MM-DD)')
    parser.add_argument('--hours', type=float, default=40.0,
                        help='Total hours for timesheet (default: 40)')

    args = parser.parse_args()
    today = datetime.now()

    if args.command in (None, 'startup', 'taskboard'):
        run_startup(args, today)
    elif args.command == 'pending':
        run_pending(today, args)
    elif args.command == 'events':
        run_events(args.filter, today)
    elif args.command == 'digest':
        run_digest(args, today)
    elif args.command == 'timesheet':
        run_timesheet(args, today)
    elif args.command == 'processes':
        run_processes(today)
    elif args.command == 'recurring':
        run_recurring(today)


def run_pending(today, args=None):
    """Every open ask, both directions, grouped by task.

    There used to be pending-out and pending-in as separate commands. They were
    the two ends of one chain — a task waiting on someone else is usually the
    same task where I owe the next move — so reading them apart hid the
    relationship. One view, two directions, no mode flag.
    """
    tasks, _, _, _ = load_tasks_with_asks()
    top_tasks = [t for t in tasks if not t.parent]
    only = getattr(args, 'filter', None) if args else None
    if only in ('all', None):
        only = None
    print(format_pending_all(top_tasks, today, only_task=only))


def run_startup(args, today):
    tasks, events, last_task_id, recurring_ids_in_use = load_tasks_with_asks()

    # Parse recurring tasks
    recurring_path = BRAIN_DIR / 'recurring_tasks.md'
    recurring_content = safe_read(recurring_path)
    recurring = parse_recurring_tasks(recurring_content) if recurring_content else []
    recurring_due = check_recurring_due(recurring, tasks, today.date(), recurring_ids_in_use)

    # Scan skills
    skills = []
    skills_dir = BRAIN_DIR / 'skills'
    if skills_dir.exists():
        for skill_path in sorted(skills_dir.glob('*/SKILL.md')):
            name = parse_skill_frontmatter(safe_read(skill_path))
            if name:
                skills.append(name)

    # Parse contacts
    contacts = parse_contacts(safe_read(BRAIN_DIR / 'contacts.md'))

    # Parse processes grouped by geography
    readme_content = safe_read(BRAIN_DIR / 'process' / 'README.md')
    processes_grouped = {}
    current_geo = "Global"
    for line in readme_content.split('\n'):
        hdr_m = re.match(r'^##\s+(.+)$', line)
        if hdr_m:
            current_geo = hdr_m.group(1).strip()
            continue
        row_m = re.match(r'^\|\s*([^|]+?)\s*\|\s*\[', line)
        if row_m:
            name = row_m.group(1).strip()
            if name and name != 'Process':
                processes_grouped.setdefault(current_geo, []).append(name)

    # taskboard without --full answers the daily question: what is on me,
    # grouped by when it falls due. --full renders the inventory instead.
    if getattr(args, "full", False):
        print(format_inventory(tasks, skills, processes_grouped, contacts, today,
                               recurring_due, events, compact=False, show_asks=True))
    else:
        print(format_taskboard_default(tasks, today, recurring_due))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("## ⚠️ Dashboard Error — Degraded Mode\n", file=sys.stdout)
        print(f"Script error: `{type(e).__name__}: {e}`\n", file=sys.stdout)
        # Fallback: list active task files
        tasks_dir = BRAIN_DIR / 'tasks'
        try:
            task_files = sorted(tasks_dir.glob('T*.md'))
            if task_files:
                print("Active tasks (raw):\n")
                for f in task_files:
                    print(f"  {f.name}")
        except Exception:
            print("Cannot read tasks directory — check file system.")
        print("\nFix the error and run `start` again.", file=sys.stdout)
        sys.exit(1)
