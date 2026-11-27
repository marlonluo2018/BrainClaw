# Email Sync Display Format

> Read this file right before writing an email sync or task update summary — the layout is easy to get subtly wrong from memory.

---

## Two-tier output (default: concise)

The summary has **two tiers**, because the full rendering is tens of KB and the user does not read it end to end.

| Tier | File | Purpose |
|------|------|---------|
| **Concise** (default, relayed in chat) | `sync_results/latest-summary-concise.md` | Decisions, actions, and one line per changed email. Target ≤ 120 lines. |
| **Full** (written, not relayed) | `sync_results/latest-summary-full.md` | Every detail for lookup: per-task email lines, full ignore/filtered tables, sync audit. |

The concise summary is relayed to the user verbatim. The full one exists so nothing is lost — the user can ask "show me the full sync" or "what did #29 say".

**Relayed once, after the gate passes.** `email_sync_verify.py` must exit 0 before any of this reaches the user. The relay is a single message: no progress narration while the sync runs, no corrections or addenda after the summary. A summary followed by "correction: …" is a defect in the run, not a style problem — the user has to read the same ground twice and work out which version stands (2026-11-18).

**Concise-tier content rules** (this is where the old format was too heavy):

| Section | Concise tier |
|---------|--------------|
| Header | Date range + email count + one-line tally (`N tasks updated (M emails) · Asks +A −C · K need your decision · I ignored/filtered`) |
| Task block meta | One line under the task header: `📧 时间线 +N · 🔁 Asks +A −C` — every touched task states its ask verdict, even when it is `无变化` |
| 🎯 Do now | Overdue + due within 3 days, **grouped by task** with a task header per group; action text truncated to ~160 chars; a new ask is prefixed `➕ ` |
| ⏳ Waiting on | Overdue or explicit-date items only, **grouped by task** the same way; a new wait is prefixed `➕ ` |
| ✖ 已关闭 | Asks this sync closed, one line each, with the `#N` of the email that closed it when a plan can attribute it |
| 📥 Needs your decision | Every unresolved/non-task email — this is the section that must never be trimmed |
| 📧 Changed | **Inside each task block, one line per email**, oldest → newest: `` `MM-DD HH:MM` #N → Sender — what it said `` — see "Changed block" below |
| 🗑 Ignored/filtered | **One summary line**: counts + how to restore |
| Audit | **One line**: files modified |

Rules for the concise tier:
- **Never drop a "needs your decision" item** — collapsing is for volume, not for judgment calls.
- Truncate long action text at ~160 chars with `…`; the full text stays in the task file and the full-tier summary.
- One line per item. No multi-line nested bullets in Do now / Waiting on.
- Counts replace enumerations: "5 ignored (4 newsletters, 1 auto-reply)" not a 5-row table.
- If a section is empty, omit the heading entirely rather than writing "none" — **except the `🔁 Asks` verdict, which is never omitted** (see "Ask verdict" below).
- **`Changed` is per-email, never collapsed** — it is the index the user reads to point at mail ("tell me about #18"). Volume reduction happens in Do now / Waiting on and the ignore/filtered footer, not here.
- **A placeholder never survives.** `{{mail #N}}` / `{{create-task #N}}` are fill-in markers; a rendered summary still containing one is unfinished and must not be relayed. `email_sync_verify.py` fails on it.

---

## Ask verdict and the ➕ / ✖ markers

The sync writes to task files without asking first, so the summary is the only place the user learns **what changed in the ask lists** — not just what they now contain. Three elements carry that, and all three are rendered from `latest-applied.json` `task_changes` (the pre-sync `asks_before` image) diffed against the task file on disk, never from a plan:

| Element | Where | Meaning |
|---------|-------|---------|
| `🔁 Asks +A −C` | task block meta line | This sync added A asks and closed C on this task |
| `🔁 Asks 无变化 (已核 #N)` | task block meta line | The reconciler audited this task against those emails and changed nothing; the `已核` part appears only when `latest-ask-applied.json` lists the task as evaluated |
| `➕ ` | prefix on a line in 🎯 Do now / ⏳ Waiting on | This ask is new in this sync; a trailing `· #N` names the email that created it, shown only when a plan attributes it |
| `✖ ` | line in the **✖ 已关闭** block | This ask was closed in this sync; the trailing `· #N` is the email that closed it, shown only when a plan attributes it |

Rules:

- **Every task the sync touched gets an ask verdict.** A block without one means the reconciler never audited that task — that is a failure to fix before relaying, not a format to accept.
- **A closed ask is never silently dropped.** It is gone from Do now / Waiting on, so the `✖ 已关闭` block is the only place it can appear. Omit the block only when nothing was closed.
- **`➕` goes on the ask where it now lives**, not in a separate list — the reader wants "what do I owe" and "what is new" in the same glance.
- **A `➕` counts as an ask change even if the line is filtered out of Do now** (a due date beyond the 3-day window). The `+A` tally is the count of changes; the visible lists are only what is due soon.
- **Never infer a source email.** No `#N` when no plan names one.

---

## Concise Template (default — relayed in chat)

One block per task, and **inside** each block: meta line → `📧 Changed` → `🎯 Do now` → `⏳ Waiting on` → `✖ 已关闭`.
There is no separate Changed section — the mail belongs to the task it changed.

```
## 📧 Email Sync — {Weekday Mon DD, YYYY} · {N} emails

**{u} tasks updated ({m} emails) · Asks +{a} −{c} · {n} need your decision · {i} ignored/filtered**

### 📌 [T163](path) AIOps Solution Design Training — China
📧 时间线 +1 · 🔁 Asks +1 −1

**📧 Changed (4)**

- `11-04 12:46` **#27** 🗓 Jia Du — accepted the rescheduled scoping call, Thu 5 Nov 16:00–17:00
- `11-04 13:01` **#24** 🗓 Xu Yue — accepted (承諾済み) the rescheduled call, Thu 5 Nov 16:00–17:00
- `11-04 19:24` **#11** → WEN WEI ZHAO — Q4 review outcome: these training requests were NOT approved
- `11-04 21:58` **#8** → HONG YANG — pushed back: why is GCG CFO involved when our CFO already approved
- `11-04 12:40` **#37** ← to Jia Du, Roxy Zhao +5 — sent the rescheduling request for the 5 Nov call

**🎯 Do now**

- ➕ 🎯 Send the updated quote to Mandy after the scoping call | no date
- 🎯 Confirm the trainer roster for the Nov 12 session | due Nov 11

**⏳ Waiting on**

- ⏳ Confirm the rescheduled 5 Nov meeting — Roxy Zhao | due Nov 5

**✖ 已关闭**

- ✖ ⏳ Confirm the rescheduled 5 Nov call slot — Roxy Zhao · #27

_No new event, already recorded: #29, #28_

### 📌 [T166](path) Agentic AI Badge Completion Push — FNC China
📧 时间线 +2 · 🔁 Asks 无变化 (已核 #18, #15)

**📧 Changed (10)**

- `11-04 14:47` **#18** → XIAOBO WANG — Technology Track now needs a **paid** exam; asked how the fee is handled
- `11-04 15:52` **#15** → Qing Yang — application submitted, now in Approver review

**🎯 Do now**

- 🎯 Answer the Technology Track fee question — XIAOBO WANG | no date

### 📥 Needs your decision

- → #10 — Radha Plumb · Take the AI Pulse Survey… — **create a task, or handle directly?**
- → #5 — Si Yan Han · LRT prelim connect within China team — **attend only, or track under T152?**

🗑 4 ignored, 11 filtered system noise · restore: `manage_ignore_candidates.py restore <entry_id>`
📋 3 files modified · full detail: `sync_results/latest-summary-full.md`
```

### Changed block — the rules that matter

| Rule | Why |
|------|-----|
| **One line per email** — never collapsed to "n emails, what changed" | The summary doubles as the index the user reads to point at mail ("tell me about #18"). Collapsing it destroys that. |
| **Oldest → newest**, by the email's own `received_time` | A thread reads as a narrative in time order; number order is an artefact of the fetch, not of the conversation. |
| **`MM-DD HH:MM` first, then `#N`** | Date+time and the email number are what get scanned and repeated back; sender and meaning follow. The year lives in the header. |
| **Only mail that changed *this* task** | One email can change two tasks; it then appears under both, each line still carrying its `#N`. |
| **Every direction — sent mail included** | A sent message that changed the task is a change to the record, so it is reported too. It shows as `← to {recipient}`; the sender is always the user, so echoing it adds nothing. |
| **Already-recorded emails get a trailer line** | `_No new event, already recorded: #29, #28_` keeps the numbers findable without pretending something changed. |
| **Counts are unique emails** — `({m} emails)` in the header | #11 changing T162 *and* T163 is one email, not two. |

Format details: the `#N` is the snapshot's email number (`latest-candidates.json` → `emails[].number`), the same number the 📥 section and the full-tier summary use. `{{mail #N}}` is a classifier placeholder — it must be replaced with the one-line meaning before relaying, and zero placeholders may survive.

**Grouping rule (Do now / Waiting on):** every task gets its own bold header line with its full link and title, and its asks hang beneath it as plain bullets — **never repeat the task link on each ask line**. A flat deadline-sorted list repeats the same task ID several times and the reader cannot recall which task a line belongs to; grouping makes each line self-identifying. Order the *tasks* by their most urgent item so the top of the section is still the most pressing thing.

---

## Ask Changes This Sync (full tier)

The full tier carries one extra table so a sync's ask edits can be reviewed without opening every task file. It is rendered from the same diff as the concise markers — `asks_before` from `latest-applied.json`, current state from disk:

```
### 🔁 Ask Changes This Sync

+2 added, −1 closed this run.

| Task | Change | Ask | Note |
|------|--------|-----|------|
| [T153](path) UNBO — KALs — China | ➕ 🎯 | 报 UNBO observation 观察员名单(Nov 26-27 班) | added |
| [T153](path) UNBO — KALs — China | ✖ ⏳ | 给每日起止时间 + 时区 | closed · #4 |
| [T154](path) UNBO — AO — China | — | (checked, no ask change) | — |
```

- One row per changed ask; a task that was checked with no change contributes no row (its `evaluated_tasks` membership is what proves it was checked).
- `Note` is `added`, `closed`, or `closed · #N` — never a guess at the closing email.
- The section appears whenever the sync touched at least one task, so "no ask changes this sync" is stated rather than implied.

---

## Symbol Convention

- `→` = **email-in** (received)
- `← to` = **email-out** (sent) — shown with the recipient, not the sender
- `🗓` = **calendar** item (an RSVP or invite notice)
- `🎯` = **my action** (I need to do/send something)
- `⏳` = **waiting** (someone else needs to act)
- `➕` = **new this sync** (an ask the sync just added)
- `✖` = **closed this sync** (an ask the sync just closed; listed under `✖ 已关闭`)
- `🔁 Asks` = the per-task ask verdict line (`+A −C`, or `无变化 (已核 #N)`)
- `#N` = the snapshot's email number — how the user refers to a specific mail

---

## Template

```
## Email Sync Summary (Date Range) — N emails

### {flag} Geo Name

**[TID](path) Task Name** | Due: YYYY-MM-DD | Last activity: YYYY-MM-DD

Updated:
- Timeline: `YYYY-MM-DD [Tag]: Description`
- Ask added: `YYYY-MM-DD → Person: description`
- Ask completed: `description`
- Field: `Due: TBD → 2026-10-15`

Emails:
- → #X — Wkd Mon DD HH:MM — Sender: one-line summary
- ← #Y — Wkd Mon DD HH:MM — to Recipient: one-line summary

Actions:
- 🎯 [action I need to take] — Contact: {name} | Due in {N}d
- ⏳ [waiting for someone] — Contact: {name} | expected {date/timeframe}

&nbsp;

**[TID](path) Task Name** | Due: YYYY-MM-DD | Last activity: YYYY-MM-DD
Updated: no changes — already up to date.

Emails:
- → #X — Wkd Mon DD HH:MM — Sender: one-line summary

Actions:
- ⏳ [what I'm waiting for] — Contact: {name} | expected {date/timeframe}

### {flag} Another Geo

**[TID](path) Task Name** | Due: YYYY-MM-DD | Last activity: YYYY-MM-DD

Updated:
- Timeline: `YYYY-MM-DD [Tag]: Description`

Emails:
- → #X — Wkd Mon DD HH:MM — Sender: one-line summary

Actions:
- 🎯 [action I need to take] — Contact: {name} | Due in {N}d

---

### ❌ Non-Task Emails

**Action needed (requires user action; some are small one-offs, some are big tasks):**
- → #X — Wkd Mon DD HH:MM — Sender: brief description
  - 🎯/⏳ Suggested: [suggested response/action or what to wait for]
  - 💡 Create task? [Yes — big action needing full task tracking / No — small one-off action, handle directly without task file]

&nbsp;

- → #Y — Wkd Mon DD HH:MM — Sender: brief description
  - 🎯/⏳ Suggested: [suggested response/action or what to wait for]
  - 💡 Create task? [Yes — big action needing full task tracking / No — small one-off action, handle directly without task file]

---

### 🚫 Ignored / Filtered Emails

**Ignored Emails (Informational — read by AI and judged as requiring no action/task; taken from `latest-applied.json`):**
| # | Sender | Subject | Reason | Entry ID |
|---|--------|---------|--------|----------|
| **#A** | Sender Name | `Subject line` | Reason | `EntryID` |
| **#B** | Sender Name | `Subject line` | Reason | `EntryID` |

*How to restore ("take it back"):* `py -3 assistant_brain/scripts/manage_ignore_candidates.py restore <entry_id>` or tell the assistant "restore email #X".

**Filtered Emails (deterministic system noise — auto-replies, OTP passcodes, recurring broadcasts; listed so a wrong filter is visible — ask the assistant to review any item that should not be here):**
| # | Sender | Subject | Filter reason |
|---|--------|---------|---------------|
| **#A** | Sender Name | `Subject line` | deterministic reason |

---

### 📝 Process Observations (only if new findings)

- T053: "vendor confirms entity" — not in offcycle-budget-approval.md (seen 2nd time)
- T044: No process file for "China vendor training" — 3 tasks followed similar path
  🎯 Say "固化流程" to codify

---

### ✅ Priority Actions

| # | Type | Task | Action | Contact | Due | Stale |
|---|------|------|--------|---------|-----|-------|
| 1 | 🎯 | [TID](path) Task Name | action I need to take | {name} | 2026-10-19 (3d overdue) | |
| 2 | ⏳ | [TID](path) Task Name | what I'm waiting for | {name} | 2026-10-23 (in 1d) | |
| 3 | 🎯 | [TID](path) Task Name | carryover ask (any active task, not only synced ones) | {name} | TBD | ⏰7d |
| 4 | ❓ | (Non-Task #X) | {suggested action — fill from the unresolved email, set type 🎯/⏳, contact, due, reposition by urgency} | {name} | {deadline} | |

- ⏰ [TID](path) Task Name — Xd inactive, no open asks — add a next step or close.

---

### 📋 Sync Audit — Files Modified

| File | Changes |
|------|---------|
| `tasks/T033-...md` | +Timeline 2026-06-08, +Ask My Actions, ✅ State checkbox #3 |
| `tasks/T044-...md` | +Timeline 2026-06-08 (with email ID) |
| `tasks/T008-...md` | no changes |

Total: X files modified, Y unchanged.
```

---

## Format Rules

1. **Geo grouping:** The `### {flag} Geo Name` sections use the task file's declared `**Geo:**` field. Never infer geo from company/brand names (e.g., PETRONAS task with Geo: China → goes under 🇨🇳 China, not 🇲🇾 ASEAN).
2. Email numbers are mandatory for ALL entries — handles for "check email #XX"
3. **Report every write.** Sync writes to task files without asking the user first, so the `Updated:` block is how the user learns what changed: list each timeline entry, each ask added/completed/removed, each decision/deadline, and each header/Tags/Contacts/RACI/Scope/Exclude/Notes change, with its actual text (from `latest-applied.json`). Never summarize as counts only.
3a. **Missing next step:** If, after apply, an open task has no open item in either `### My Actions` or `### Waiting on Others`, add a line `⚠️ No next step recorded — please tell me what this task is waiting on.` to that task's `Actions:` block. Do not invent an ask to fill the gap.
4. If a matched task required no updates, state "Updated: no changes — already up to date." — still list its Emails section
5. Each task has two sub-sections: **Emails** (→ in / ← out) then **Actions** (🎯 my action / ⏳ waiting), each line as a list item (`- `). Use one or both action types as appropriate
   - Every task section has an `Actions:` block, including `Updated: no changes — already up to date.` It reflects the task's currently open asks from its `## Asks` section, not only emails received this run. See template lines 38–45.
   - Show only open items: check the task's `## Asks` and `## Current State`, and leave out anything marked `[x]`, `[✅]`, struck through (`~~`), or suffixed `✅`. An email about a completed action is informational; it doesn't reopen it.
6. Separate tasks with `&nbsp;` (blank spacer line) for visual clarity — no `---` horizontal rules between tasks. Add a blank line after the task header line (`**[TID](path) ...**`) so the `Updated:` label always starts its own paragraph.
7. Non-Task "Action needed" items show the email with `→`/`←` prefix as a top-level list item (`- → #X — ...`), then indented sub-items `  - 🎯/⏳ Suggested:` and `  - 💡 Create task?`. Separate each "Action needed" email entry with `&nbsp;` (blank spacer line) for visual clarity.
7a. **Every content line must be a Markdown list item, table row, or separated by a blank line** — plain adjacent text lines get merged into one paragraph when rendered (GFM soft-line-break behavior). Lines under `Emails:`, `Actions:`, Non-Task entries, and the stale catch-all lines therefore start with hyphens; Priority Actions render as a compact Markdown table; never emit bare adjacent text lines.
8. Email numbers are sequential across the entire summary (not per-task)
9. **Contact attribution:** The `Contact: {name}` in `🎯`/`⏳` lines is the person relevant to that specific action — NOT the task's generic primary contact. Match the person to the verb.
10. **Overdue vs ask age:** "overdue" refers to the task's Due date. When surfacing a specific ask, show the ask's age (e.g., "ask: 3d ago") separately from task overdue.
11. **Priority Actions (consolidated, stale merged in):** The skeleton renders a single deterministic table of every **open** ask across ALL active tasks (not only tasks synced this run) — one row per ask, both 🎯 and ⏳, same-task rows adjacent, sorted by due date (overdue first, TBD last, stale first within a tie). The `Stale` column flags tasks past their inactivity threshold (`⏰Nd`; P1 > 3d, P2 > 7d, P3 > 14d). There is NO separate stale-tasks section. The classifier only fills the `(Non-Task #X)` placeholder rows from unresolved emails (action text, type, contact, due) and repositions them by urgency — it never removes, rewords, or reorders task-ask rows. Stale tasks with zero open asks appear as catch-all lines under the table (`⏰ [TID] — Xd inactive, no open asks — add a next step or close`). **Never include an action that is already completed in the task file** (see rule 5). A new email about a completed action is NOT a new action — it is confirmation/follow-up only.
12. **Section header visibility:** Use `---` horizontal rule before `### ✅ Priority Actions` and `### ❌ Non-Task Emails`. Keep the emoji-prefixed `###` headers so sections stand out.
13. **Task creation suggestion (Non-Task):** For EACH non-task actionable email, include `💡 Create task? [Yes — {reason}]` or `[No — {reason}]`.
14. **Sync Audit:** List EVERY task file evaluated. For modified files include field-level results such as `+Timeline`, `+Ask`, `✅ State`, `Scope`, `Exclude`, `Tags`, `Contacts`, `RACI`, `EPD`, or `Notes`. Unmodified: "no changes". Never omit. The audit is rendered from `latest-applied.json`, not the intended plan.
15. **No rejected emails under tasks:** Only list emails that PASS semantic judgment under a task. Emails rejected during scope validation (wrong task, scope mismatch, irrelevant content) must NOT appear under the matched task. Move actionable or uncertain rejected matches to Non-Task review; list them under Ignored only after semantic ignore is confirmed in `latest-applied.json`. Never silently omit a relevant email or show "❌ Scope mismatch" lines under a task.
16. **Skip empty tasks:** If a task has zero valid emails after semantic judgment (all were rejected or already known with no updates), do NOT show that task in the summary at all.
17. **Ignore metadata awareness:** If `latest-candidates.json` contains items with `review_status: ignored`, treat those emails as already suppressed by `assistant_brain/sync_results/ignore_candidates.json` and do not ask the user about them again unless the user says they may be task-related and wants them restored for review.
18. **Semantic ignore only:** Never equate unmatched with ignored. Add an email to the incremental ignore pool only after the classifier affirmatively determines from its content that it is informational and requires no task or action. Ignore registrations are submitted in `latest-plan.json` and become valid only when confirmed in `latest-applied.json`; do not call the ignore manager separately during sync. List applied ignores with full Entry IDs so the user can review or restore them. Unmatched actionable or uncertain emails belong under Non-Task / unresolved review, not the ignore pool.

19. **Applied-result source of truth:** Task updates and ignored-email tables must be rendered from `assistant_brain/sync_results/latest-applied.json`. If apply failed, was rejected as stale, or the applied report does not match the current snapshot, do not present a successful sync summary.
20. **Unresolved visibility:** Every relevant email that is neither task-updated nor semantically ignored must remain visible under Non-Task Emails with a concrete action/review recommendation. Never silently drop uncertain items.
