"""Show the reply-source candidates a task file already knows about.

Every recorded mail carries its EntryID (and usually its ConversationID) on a
timeline line, so the task file can say which threads are open and which of them
somebody is waiting on — before anyone opens the mailbox.

    py -3 assistant_brain/scripts/reply_source.py T163
    py -3 assistant_brain/scripts/reply_source.py T163 --json

Read-only: it never touches Outlook and never decides for you. `--json` is for the
agent; the plain output is for the user when a choice has to be made.

Caveat it always prints: the task file only knows the mail it has recorded, so it
can lag the mailbox. `reply`/`redirect` re-check against the live thread and refuse
a source that is not the newest message.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TASKS_DIR = REPO_ROOT / "assistant_brain" / "tasks"

EMAIL_MARKER = re.compile(r"<!--\s*email:([^>]+?)\s*-->")
CONV_MARKER = re.compile(r"<!--\s*conversation:([^>]+?)\s*-->")
LINE = re.compile(r"^-\s+\*\*(?P<date>[^*]+)\*\*\s*(?P<rest>.*)$")
TAG = re.compile(r"^\[(?P<tag>[a-z-]+)\]\s*(?P<text>.*)$")
DATE_PARTS = re.compile(
    r"(?P<mon>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+(?P<day>\d{1,2}),\s*(?P<year>\d{4})"
    r"(?:\s+(?P<hour>\d{1,2}):(?P<minute>\d{2}))?"
)


def _parse_date(text: str) -> datetime:
    """Timeline dates are 'Wkd Mon DD, YYYY[ HH:MM]'. Order by the real date —
    the file is not guaranteed to be strictly newest-first."""
    m = DATE_PARTS.search(text or "")
    if not m:
        return datetime.min
    try:
        return datetime(
            int(m.group("year")),
            datetime.strptime(m.group("mon"), "%b").month,
            int(m.group("day")),
            int(m.group("hour") or 0),
            int(m.group("minute") or 0),
        )
    except ValueError:
        return datetime.min


def find_task(task_id: str) -> Path:
    key = task_id.strip().upper()
    if key.endswith(".MD"):
        path = Path(task_id)
        return path if path.is_absolute() else REPO_ROOT / path
    matches = sorted(TASKS_DIR.glob(f"{key}-*.md"))
    if not matches:
        raise SystemExit(f"error: no task file for {task_id} under {TASKS_DIR}")
    return matches[0]


def _clean(text: str) -> str:
    text = EMAIL_MARKER.sub("", text)
    text = CONV_MARKER.sub("", text)
    text = re.sub(r"<!--.*?-->", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _direction(tag: str) -> str:
    if tag in ("email-in", "slack-in", "calendar"):
        return "in"
    if tag in ("email-out", "slack-out"):
        return "out"
    return "note"


def collect(path: Path) -> dict:
    threads: dict[str, dict] = {}
    order: list[str] = []
    unattributed: list[dict] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        m = LINE.match(raw.strip())
        if not m:
            continue
        email = EMAIL_MARKER.search(raw)
        conv = CONV_MARKER.search(raw)
        if not email:
            continue
        tag_m = TAG.match(m.group("rest").strip())
        tag = tag_m.group("tag") if tag_m else "note"
        text = _clean(tag_m.group("text") if tag_m else m.group("rest"))

        if not conv:
            unattributed.append(
                {
                    "date": m.group("date").strip(),
                    "direction": _direction(tag),
                    "entry_id": email.group(1),
                    "summary": text[:160],
                }
            )
            continue

        key = conv.group(1)
        if key not in threads:
            order.append(key)
            threads[key] = {"conversation_id": key, "messages": []}
        threads[key]["messages"].append(
            {
                "date": m.group("date").strip(),
                "direction": _direction(tag),
                "tag": tag,
                "entry_id": email.group(1),
                "summary": text[:160],
            }
        )

    result = []
    for key in order:
        msgs = sorted(threads[key]["messages"], key=lambda m: _parse_date(m["date"]))
        inbound = [x for x in msgs if x["direction"] == "in"]
        outbound = [x for x in msgs if x["direction"] == "out"]
        real = [x for x in msgs if x["direction"] in ("in", "out")] or msgs
        last = real[-1]
        result.append(
            {
                "conversation_id": key,
                "messages": len(msgs),
                "newest_message": {k: last[k] for k in ("date", "direction", "entry_id", "summary")},
                "last_inbound": (
                    {k: inbound[-1][k] for k in ("date", "entry_id", "summary")}
                    if inbound else None
                ),
                "last_outbound": (
                    {k: outbound[-1][k] for k in ("date", "entry_id", "summary")}
                    if outbound else None
                ),
                "last_message_is_inbound": last["direction"] == "in",
                "recommended_source": last["entry_id"],
            }
        )
    result.sort(key=lambda t: _parse_date(t["newest_message"]["date"]), reverse=True)
    return {
        "task": path.name,
        "threads": result,
        "unattributed": unattributed,
    }


def render(payload: dict, limit: int = 8) -> str:
    threads = payload["threads"]
    out = [f"Reply sources recorded in {payload['task']}", ""]
    for i, t in enumerate(threads[:limit], 1):
        flag = (
            "最后一封是对方来信（未回，或已用别的方式处理但没记录）"
            if t["last_message_is_inbound"]
            else "最后一封是我方发出"
        )
        out.append(f"[{i}] {t['messages']} 封 · {flag} · 最近 {t['newest_message']['date']}")
        if t["last_inbound"]:
            out.append(f"    他方最新：{t['last_inbound']['date']} — {t['last_inbound']['summary']}")
        if t["last_outbound"]:
            out.append(f"    我方最新：{t['last_outbound']['date']} — {t['last_outbound']['summary']}")
        out.append(f"    建议回复源：{t['recommended_source']}")
        out.append("")
    if len(threads) > limit:
        out.append(f"（另有 {len(threads) - limit} 条更早的线程；--limit 0 显示全部）")
        out.append("")
    if payload["unattributed"]:
        out.append(
            f"未标注会话的记录 {len(payload['unattributed'])} 条（多为较早的同步条目，不单独算一条线程）"
        )
        out.append("")
    if len(threads) > 1:
        out.append(f"任务里有 {len(threads)} 条线程 —— 起草前请确认用哪一条。")
    elif threads:
        out.append("只有一条线程；仍按邮件流程确认回复源。")
    out.append(
        "注意：任务文件只知道自己记录过的邮件，可能落后于邮箱；发送前 reply/redirect "
        "会再核对实时线程，源不是最新会拒发。"
    )
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", help="Task ID (T163) or path to the task file")
    parser.add_argument("--json", action="store_true", help="Machine-readable output")
    parser.add_argument("--limit", type=int, default=8, help="Max threads to list (0 = all)")
    args = parser.parse_args(argv)

    payload = collect(find_task(args.task))
    if not payload["threads"]:
        print("No recorded email threads on this task.", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(render(payload, limit=args.limit if args.limit > 0 else len(payload["threads"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
