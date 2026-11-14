"""BrainClaw follow-up automation — scans for stale tasks and outputs structured data for follow-up drafting."""

import re
import json
import argparse
from datetime import date

from shared_config import (BRAIN_DIR, PROJECT_ROOT, stale_threshold, PROCESS_MATCH_RULES, safe_read,
                           scan_tasks, _parse_date_field, configure_utf8_stdio, ask_is_closed)

configure_utf8_stdio()


def parse_task_file(content: str) -> dict:
    """Extract timeline, asks, category, and current state from a task file."""
    result = {
        "category": "",
        "geo": "",
        "last_timeline_date": None,
        "timeline_entries": [],
        "asks_in": [],
        "asks_out": [],
        "current_state_items": [],
        "contacts": [],
    }

    lines = content.split('\n')
    section = None

    for line in lines:
        # Header fields
        cat_m = re.match(r'^\*\*Category:\*\*\s*(.+)$', line)
        if cat_m:
            result["category"] = cat_m.group(1).strip()
            continue

        geo_m = re.match(r'^\*\*Geo:\*\*\s*(.+)$', line)
        if geo_m:
            result["geo"] = geo_m.group(1).strip()
            continue

        # Section tracking
        if line.strip() == '## Timeline':
            section = 'timeline'
            continue
        elif line.strip() in ('### Owed to me', '### Waiting on Others'):
            section = 'asks_in'
            continue
        elif line.strip() in ('### Owed by me', '### My Actions'):
            section = 'asks_out'
            continue
        elif line.strip() == '## Current State':
            section = 'current_state'
            continue
        elif line.strip() == '## Contacts':
            section = 'contacts'
            continue
        elif line.startswith('## ') or line.strip() == '---':
            if section:
                section = None
            continue

        # Parse timeline entries (both ISO and Wkd Mon DD, YYYY formats)
        if section == 'timeline':
            tm = re.match(r'^- \*\*(\d{4}-\d{2}-\d{2})\*\*\s*\[(.+?)\]:?\s*(.+)$', line)
            if tm:
                result["timeline_entries"].append({
                    "date": tm.group(1),
                    "tag": tm.group(2),
                    "description": tm.group(3),
                })
                continue
            tm = re.match(r'^- \*\*(\d{4}-\d{2}-\d{2})\*\*\s+(.+)$', line)
            if tm:
                result["timeline_entries"].append({
                    "date": tm.group(1),
                    "tag": "",
                    "description": tm.group(2),
                })
                continue
            # Optional time-of-day or time-range may follow the date inside the
            # bold header: "**Mon Nov 02, 2026 20:12**", "**Mon Nov 02, 2026 ~17:45**",
            # "**Mon Nov 02, 2026 14:29–14:37**". Without allowing this, every
            # timed entry was silently skipped.
            tm2 = re.match(r'^- \*\*([A-Z][a-z]{2} [A-Z][a-z]{2} \d{1,2}, \d{4})(?:[^*]*)\*\*\s*\[(.+?)\]:?\s*(.+)$', line)
            if tm2:
                d = _parse_date_field(tm2.group(1))
                result["timeline_entries"].append({
                    "date": d.isoformat() if d else tm2.group(1),
                    "tag": tm2.group(2),
                    "description": tm2.group(3),
                })
                continue
            tm2 = re.match(r'^- \*\*([A-Z][a-z]{2} [A-Z][a-z]{2} \d{1,2}, \d{4})(?:[^*]*)\*\*\s+(.+)$', line)
            if tm2:
                d = _parse_date_field(tm2.group(1))
                result["timeline_entries"].append({
                    "date": d.isoformat() if d else tm2.group(1),
                    "tag": "",
                    "description": tm2.group(2),
                })

        # Parse owed-to-me asks
        elif section == 'asks_in':
            if ask_is_closed(line):
                continue
            am = re.match(r'^- (.+?) ⏳ (.+?): (.+)$', line)
            if am:
                result["asks_in"].append({
                    "date": am.group(1).strip(),
                    "person": am.group(2).strip(),
                    "what": am.group(3).strip(),
                })

        # Parse owed-by-me asks
        elif section == 'asks_out':
            if ask_is_closed(line):
                continue
            am = re.match(r'^- \[.\]\s*(.+?) 🎯 (?:(?:to )?(.+?): )?(.+)$', line)
            if am:
                result["asks_out"].append({
                    "date": am.group(1).strip(),
                    "person": am.group(2).strip() if am.group(2) else "Me",
                    "what": am.group(3).strip(),
                })

        # Parse current state
        elif section == 'current_state':
            cs_checked = re.match(r'^- \[(x|✅)\]\s+(.+)$', line)
            cs_unchecked = re.match(r'^- \[( |⏳)\]\s+(.+)$', line)
            if cs_checked:
                result["current_state_items"].append({"done": True, "text": cs_checked.group(2)})
            elif cs_unchecked:
                result["current_state_items"].append({"done": False, "text": cs_unchecked.group(2)})

        # Parse contacts
        elif section == 'contacts':
            cm = re.match(r'^- \*\*(.+?):\*\*\s*(.+?)(?:\s*\((.+?)\))?$', line)
            if cm:
                name_email = cm.group(2).strip()
                email_m = re.search(r'<(.+?)>|\((.+?@.+?)\)', name_email)
                email = email_m.group(1) or email_m.group(2) if email_m else ""
                name = re.sub(r'\s*[<(].+?[>)]', '', name_email).strip()
                result["contacts"].append({
                    "role": cm.group(1).strip(),
                    "name": name,
                    "email": email,
                })

    # Determine last (most recent) timeline date — always the MAX date, never the
    # first bullet: timelines are not strictly newest-first, so taking [0] can
    # report an older date than the file actually contains.
    if result["timeline_entries"]:
        iso_dates = [e["date"] for e in result["timeline_entries"] if re.match(r'^\d{4}-\d{2}-\d{2}$', e["date"])]
        if iso_dates:
            result["last_timeline_date"] = max(iso_dates)
        else:
            parsed_dates = [
                d for d in (_parse_date_field(e["date"]) for e in result["timeline_entries"]) if d
            ]
            if parsed_dates:
                result["last_timeline_date"] = max(parsed_dates).isoformat()
            else:
                result["last_timeline_date"] = result["timeline_entries"][0]["date"]

    return result


def match_process(category: str, geo: str) -> str | None:
    cat_lower = category.lower() if category else ""
    geo_lower = geo.lower() if geo else ""

    for rule in PROCESS_MATCH_RULES:
        if rule["geo"] and rule["geo"].lower() != geo_lower:
            continue
        if any(kw in cat_lower for kw in rule["keywords"]):
            return rule["file"]

    return None


def get_process_step_info(process_file: str, current_state: list) -> dict | None:
    process_path = BRAIN_DIR / 'process' / process_file
    content = safe_read(process_path)
    if not content:
        return None

    steps = []
    in_steps = False
    for line in content.split('\n'):
        if line.strip() == '## Steps':
            in_steps = True
            continue
        if in_steps and line.startswith('## '):
            break
        if in_steps:
            sm = re.match(r'^\d+\.\s+\*\*(.+?)\*\*\s*[—–-]\s*(.+)$', line)
            if sm:
                steps.append({"name": sm.group(1), "description": sm.group(2)})

    if not steps:
        return None

    # Determine current step from current_state checkboxes
    completed_count = sum(1 for item in current_state if item["done"])
    current_step_idx = min(completed_count, len(steps) - 1)

    return {
        "total_steps": len(steps),
        "current_step": current_step_idx + 1,
        "step_name": steps[current_step_idx]["name"],
        "step_description": steps[current_step_idx]["description"],
    }


def find_stale_tasks(today: date, target_task: str = None) -> list:
    scanned_tasks, _, _ = scan_tasks()
    results = []

    for st in scanned_tasks:
        if target_task and st.id != target_task:
            continue

        task_file = PROJECT_ROOT / st.path
        content = safe_read(task_file)
        if not content:
            continue

        parsed = parse_task_file(content)
        priority = st.priority or "P3"
        threshold = stale_threshold(priority)

        # Calculate days since last activity
        last_date_str = parsed["last_timeline_date"]
        if not last_date_str:
            continue

        try:
            last_date = date.fromisoformat(last_date_str)
        except ValueError:
            continue

        days_inactive = (today - last_date).days

        # For targeted task, skip stale check
        if not target_task and days_inactive <= threshold:
            continue

        # Build result
        entry = {
            "task_id": st.id,
            "title": st.title,
            "path": st.path,
            "priority": priority,
            "geo": st.geo,
            "days_inactive": days_inactive,
            "threshold": threshold,
            "last_activity": last_date_str,
            # Timeline is newest-first; strip hidden email/conversation markers
            "timeline_tail": [
                {
                    "date": e["date"],
                    "tag": e["tag"],
                    "description": re.sub(
                        r"\s*<!-- (?:email|conversation):[^>]+? -->", "", e["description"]
                    ).strip(),
                }
                for e in parsed["timeline_entries"][:3]
            ],
        }

        # All pending asks owed to me
        if parsed["asks_in"]:
            entry["waiting_on"] = []
            for ask in parsed["asks_in"]:
                ask_date = ask["date"]
                parsed_date = _parse_date_field(ask_date)
                ask_days = (today - parsed_date).days if parsed_date else None
                entry["waiting_on"].append({
                    "person": ask["person"],
                    "ask": ask["what"],
                    "since": ask_date,
                    "days_waiting": ask_days,
                })

        # Process step info
        category = parsed["category"]
        geo = parsed["geo"] or st.geo
        process_file = match_process(category, geo)

        if process_file:
            step_info = get_process_step_info(process_file, parsed["current_state_items"])
            if step_info:
                entry["process_step"] = f"Step {step_info['current_step']}/{step_info['total_steps']}: {step_info['step_description']}"
                entry["process_file"] = process_file

        # All pending actions I owe (from asks_out)
        if parsed["asks_out"]:
            entry["owed_by_me"] = []
            for ask in parsed["asks_out"]:
                out_date = ask["date"]
                parsed_date = _parse_date_field(out_date)
                out_days = (today - parsed_date).days if parsed_date else None
                entry["owed_by_me"].append({
                    "person": ask["person"],
                    "ask": ask["what"],
                    "since": out_date,
                    "days_pending": out_days,
                })

        # Suggested recipient: prioritize asks_out (action I need to take)
        # over asks_in (chase someone else) — action items are more urgent
        if entry.get("owed_by_me"):
            entry["suggested_recipient"] = entry["owed_by_me"][0]["person"]
            entry["suggested_ask"] = entry["owed_by_me"][0]["ask"]
            entry["action_type"] = "owed_by_me"
        elif entry.get("waiting_on"):
            entry["suggested_recipient"] = entry["waiting_on"][0]["person"]
            entry["suggested_ask"] = entry["waiting_on"][0]["ask"]
            entry["action_type"] = "waiting_on"
        else:
            # No open ask recorded: the task is accountable to its Requester —
            # suggest them rather than an arbitrary non-Requester contact.
            requester = next(
                (c for c in parsed["contacts"] if c["role"] == "Requester" and c["name"]),
                None,
            )
            if requester:
                entry["suggested_recipient"] = requester["name"]
                if requester["email"]:
                    entry["suggested_email"] = requester["email"]
                entry["action_type"] = "contact"
            elif parsed["contacts"]:
                entry["suggested_recipient"] = parsed["contacts"][0]["name"]
                if parsed["contacts"][0]["email"]:
                    entry["suggested_email"] = parsed["contacts"][0]["email"]
                entry["action_type"] = "contact"

        results.append(entry)

    # Sort by priority (P1 first), then by days_inactive descending
    priority_order = {"P1": 0, "P2": 1, "P3": 2}
    results.sort(key=lambda x: (priority_order.get(x["priority"], 9), -x["days_inactive"]))

    return results


def main():
    parser = argparse.ArgumentParser(description='BrainClaw follow-up scanner')
    parser.add_argument('--task', type=str, help='Focus on a specific task (e.g., T041)')
    parser.add_argument('--dry-run', action='store_true', default=True, help='Output JSON only (default)')
    args = parser.parse_args()

    today = date.today()
    results = find_stale_tasks(today, target_task=args.task)

    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
