# Views Config

> Thresholds and display preferences for view commands (`status`, `owed`, `waiting`, `before`). Read this file before computing a view; thresholds live only here.
>
> **Implementation:** Scripts parse this file at import time (`assistant_brain/scripts/shared_config.py`). **Edit the tables below; do not edit `shared_config.py`** — it only supplies fallbacks for a table that cannot be read.

**Last Updated:** 2026-05-16

---

## Staleness Thresholds (no activity warnings)

| Task category | "Going stale" threshold |
|---------------|-------------------------|
| P1 (active) | 3 days no Timeline activity |
| P2 (active) | 7 days no Timeline activity |
| P3 (active) | 14 days no Timeline activity |
| Any status: 🔴 Blocked | 14 days no follow-up on blocker |
| Any task waiting on a stakeholder | 14 days no inbound from them |

> "Activity" = any Timeline entry dated after threshold.

---

## Owed-by-me Overdue Thresholds

| Recipient power | Overdue trigger |
|-----------------|-----------------|
| High Power stakeholder | 1 day past `response_due` |
| Medium Power | 2 days past `response_due` |
| Low Power / unknown | 3 days past `response_due` |
| No `response_due` set | Standard: 3-5 business days from ask date |

---

## Status Defaults (single-task `status T###` view)

When the user runs `status T###`, show:

- **Header line:** ID, Title, Status, Priority, Created Nd ago
- **Now:** Current blocking item (oldest open `[blocker]` or `[waiting]`)
- **My Actions:** Open items from `Asks > My Actions`, sorted by overdue first
- **Waiting on Others:** Open items from `Asks > Waiting on Others`, sorted by waiting duration
- **Stale flag:** if no activity past staleness threshold
- **Recent decisions:** Last 3 Timeline entries tagged `[decision]`, `[milestone]`, or `[delivery]`
- **Recent activity:** Last 5 Timeline entries (any tag), most recent first

If a section has no content, omit it (don't print "(none)").

---

## Pending Series — Grep Patterns

> **Implementation:** The `pending` commands parse `tasks/T*.md` through **one** grammar, `shared_config.parse_ask_line()`. The patterns below describe that grammar; they are what the parser accepts, not a separate Grep the model runs by hand.

`pending:out` (alias: `owed` / `待我处理`):

- Line shape: `- [ ] {Due: <date>} 🎯 [to <person>: ]<what>`
- Regex: `^- \[.\]\s*\{Due:\s*([^}]+?)\s*\}\s*🎯\s*(?:to (.+?): )?(.+)$`
- `<date>` is `Wkd Mon DD, YYYY` or ISO `YYYY-MM-DD`; `TBD` is allowed.
- The recipient is optional: an internal self-action has no `to <person>:`.
- A line is open unless it is checked `[x]` or carries a closure marker (`~~`, `**resolved`, `**withdrawn`, `**cancelled`, `**dropped`, `no longer needed`).
- Sort: priority → overdue severity (most overdue first)

`pending:in` (alias: `waiting` / `等待`):

- Line shape: `- {Due: <date>} ⏳ <person>: <what>`
- Regex: `^-\s*\{Due:\s*([^}]+?)\s*\}\s*⏳\s*(?:(.+?): )?(.+)$`
- Sort: priority → wait duration (longest first)

`pending` (unified):

- Runs both patterns, outputs both sections

---

## "Before [person/meeting]" Defaults

> **Implementation:** Grep first, then read only matching files. Grep the person's name (and aliases from registry) across `tasks/T*.md` with `output_mode: files_with_matches`, then Read only the (typically small) subset of matching task files.

`before {person}` or `before {meeting context}`:
- Grep for the person's name across `tasks/T*.md` → small subset of files
- Read only those files
- For each task, show:
  - Task ID, title, status
  - Their RACI role
  - Last Timeline entry mentioning them
  - Open Asks owed by/to them on this task
- Suggest a draft agenda: open asks first, then long-untouched items, then heads-up items

---

## Notes for AI

- **Startup is minimal.** The default startup output is a "需要你" block, one line of counts, five recent events, and one line per task with ask counts. Full per-ask detail is behind `dashboard.py --full`, and behind the `status T###` / `pending` views. A healthy state renders no 需要你 block at all.
- **All operations are read-time and focus-driven.** `status T###` reads one task file. `owed` / `waiting` use a single Grep across `tasks/T*.md`. `before {person}` greps for the person's name then reads only the matching subset.
- **Never store view results.** Always recompute from task files + grep + this config.
- **Empty sections collapse.** Don't print headings for sections with zero items.
- **All thresholds are user-tunable.** If user says "make P1 staleness 5 days", update this file, not workflow files.
- **When config is silent on a case, default to conservative** (longer threshold, more items shown). Better to surface than to hide.
