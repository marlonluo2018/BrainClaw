# Email Workflow

> The single home for email rules: search, drafting and sending, email sync, recording email into tasks, and follow-ups. Command syntax lives in `assistant_brain/skills/outlook_com_skill/SKILL.md` — read it before running Outlook commands.

---

## Find Emails

**Triggers:** "find emails about [topic]", "find all emails from [person]", "search for [keyword]", "find thread", "find related"

1. If the email belongs to a task, get its EntryID from the task timeline and use `get-email <EntryID>` — no search needed.
2. Otherwise start narrow: 7–14 days, the most specific keywords. If the query contains an email address, search with `--from`/`--to` on that address first rather than a display name or keywords.
3. Widen `--days` only if nothing is found; then escalate to `find-thread` (same ConversationID) or `find-related`.
4. Present results with their EntryIDs, chronologically with 📥/📤 folder markers.

Don't run a full email sync just to check one person or thread — a targeted `find` + `get-email` is far cheaper.

`assistant_brain/sync_results/` keeps the output of the last sync run; use it to look up EntryIDs instead of re-syncing. When you quote, summarize, or reply to a specific email, read it with `get-email`.

---

## Send Flow (reply / forward / redirect / compose / batch forward / send-draft)

Every outgoing email goes through the same steps, in order, starting with **what the user actually asked for** — a request can mean "show me what arrived", "draft a reply", or "chase them", and picking the wrong one wastes the turn. From step 1 on, the point is that recipients, subject, and thread state come from the actual message, not from memory or a summary.

### 0. Work out what the user actually wants before touching anything

A request like "Sadique replied" or "follow up with Janice" carries an intent, and the same words can mean several things: *show me what just arrived*, *draft a reply*, *check the earlier thread*, or *chase them*. Starting on the wrong one costs a round trip and reads as not listening.

**Read the intent out of the words before acting.** "X emailed me" says new mail has arrived → open the newest one. "Reply to X" says a draft is wanted → read, then draft. "Follow up with X" says I owe a chase → check what is outstanding first.

**When the intent is genuinely ambiguous, ask one short question and stop** — "Read his latest, or draft a reply?" — rather than picking the most literal reading and proceeding. One question is cheaper than a wrong direction.

**This step outranks step 1.** If the user's words indicate something has *just* arrived, reading that new message comes before any task-file lookup; the task file is the cross-reference, never a substitute for the message the user is pointing at.

### 1. Identify the source

**New mail the user just mentioned → start there.** Search the mailbox for that sender, newest first (`find --from "<name>" --days N`), and open the top hit. Do not go to the task file first in this case: the task file cannot contain a message that has not been recorded yet, and going there delays the one thing the user asked about.

**Otherwise (drafting, chasing, reconstructing context) → task file first.** The task timeline already holds the EntryIDs of the emails behind it and the decisions, numbers and recipients they carry; searching the mailbox first re-derives facts already written down and risks quoting a message the task file has since recorded as superseded.

- Find the task, then take the target EntryID from its timeline (`<!-- email:ENTRYID -->`) — no search needed.
- If the task file names the change but not the message (e.g. "informed Janice on 19 Nov"), use that date and recipient to narrow, then confirm with `get-email`.
- Only when no task covers the correspondence: search Inbox/Sent Items, preferring the latest active sub-thread; if still ambiguous, ask the user which thread to use or whether to compose new.

**The reply source is the newest message in the conversation — not your own last sent copy.** The quoted history under a reply is whatever the source item held: replying from your own Sent copy quotes the thread up to *your* message, so anything the counterpart sent afterwards is absent, and they open a reply that appears to ignore their last mail. Before choosing a source, check whether the thread has moved on (`find-thread <EntryID>` when the thread has both directions, or the task file's latest timeline entry). `reply` and `redirect` enforce this deterministically — both exit 2 with the newer message's time, sender and EntryID when a newer inbound message exists; reply to that one instead of reaching for `--allow-stale-source`.

**Ask which thread when the task holds more than one.** `py -3 assistant_brain/scripts/reply_source.py T###` lists every thread the task file recorded (newest first, with each side's latest message and the suggested source); run it before drafting on a task with a long correspondence. **One thread → proceed without asking.** **Two or more plausible threads → ask the user which one, in one short question** ("回 Tao Han 那条 PR 线程，还是 Jia Du 那条培训大纲线程？") — then draft. The script reads only what the task recorded: entries written without a `<!-- conversation:... -->` marker cannot be grouped, so its list can be incomplete, and it never overrides the live check inside `reply`.

**Name the source in the draft presentation.** The Action Type line carries one clause saying which message is being answered and that it is the thread's newest — `Reply — same thread, source: his 12:52 mail (newest in thread)`. The user approves a send path, not only a body; a source they cannot see is the one thing they cannot catch.

### 2. Read it

Read the source message or full thread with `get-email` in the current turn and note its actual To, CC, subject, and body. Never state an inherited subject or recipient list you haven't just read.

**Then reconcile the email against the task file before drafting.** Where they disagree, the message is the record of what was actually said and the task file is the record of what it meant; a mismatch (a recipient the task file does not list, a number that has moved, a thread the file calls closed) is something to resolve in this turn, not to average out in the draft.

### 3. Draft, iterate, and self-review (root agent end to end)

**中文名核对 (hard rule, 2026-11-23).** 一条规则、无例外：**邮件里用拼音，除非名字已被确认。** 出现中文称谓时先全部抓出来（含 肖老师/王工/老张 这类称呼），再 ① 查 `contacts.md` —— 不在就用拼音；② 对已登记的人用收件人 Bluepage `name.native` 比对 —— 不一致、或 Bluepage 没填 native 名（覆盖率仅约 21%）无法核对的，同样改用拼音。一次性收件人（如 badge 学员）**不进** contacts.md，邮件里直接用拼音；contacts.md 另有一套维护办法，不由邮件流程顺手写入。`screen_outgoing_body.py --to <收件人>` 输出的 `中文称谓核对` 区块须原样粘进 review（规则见 `EMAIL_REVIEW_RULEBOOK.md` → 中文名核对）。

**The root agent drafts, iterates, and reviews — no subagent in the loop.** Read the task file and `contacts.md`, apply tone rules, write the body to `outbox/T###-<topic>-YYYYMMDD.html` (taskless compose: `outbox/compose-<topic>-YYYYMMDD.html`). Iteration feedback ("shorter", "add link", "drop the EPD number") is applied by editing the file directly and re-presenting — seconds, not a subagent round-trip.

**Self-review is mandatory and format-locked, not vibes.** Before every presentation, review the draft against `assistant_brain/formats/EMAIL_REVIEW_RULEBOOK.md` — that file is the **review rulebook** (screening table, the two deliberation classes, approval-route row, severity meanings), written to be applied by whoever holds it. **Reading the rulebook is part of conducting the review, every time:** if its full text is not already in context from this session, Read it first, then review — a review performed without the rulebook in context is invalid, no matter how well the reviewer remembers it. Working the rulebook removes the drafter's blind spot: the checks are explicit, ordered, and the same every time. The review is only valid if produced in the rulebook's output format — audience classification line, scanner line, 🔴 high findings with exact quotes, 🟡 low findings, checked-clean line. A review that summarizes ("looks clean") instead of working the table is not a review. Then run `py -3 assistant_brain/scripts/screen_outgoing_body.py <file> --subject "..."` as an independent pattern check (带 `--to <收件人>`；其 `chinese-name-unregistered` 与 `unverified-chinese-name` 为 hard high，`unverified-chinese-name-unconfirmed` 为待确认；都不可清除，修法是改拼音或先登记 contacts.md；`中文称谓核对` 区块原样粘进 review，缺此行 review 无效) — fold its findings into the review; anything it flags that your semantic pass cleared still appears as 🟡 "scanner flag, cleared for this audience".

**The review's known limit:** pattern checks and the rulebook cover known leakage shapes (identifiers, links, deliberation phrasings, approval routes, unconfirmed numbers). Reworded or novel phrasings can slip past both — the mitigations are that you (root agent) wrote the draft and read it again line by line against the table, and the user reads the body in full before approving. If a draft touches a genuinely new situation (recipient type or information category not covered by the table) and the call is uncertain, ask the user — do not guess and do not spawn a subagent.

**Referent correctness is a drafting duty, not a review duty (Marlon directive 2026-11-02, after the Jiao Yang forward incident):** the review screens for leakage, NOT for factual correctness — a note can pass every rulebook row and still point the recipient at the wrong plan row. Three drafting-stage rules close that gap:

1. **Verify referents before writing.** Any identifier the note asserts as "the thing you need" (EPD row ID, brief number, date, entry point) must be checked against the system of record **in the same turn** (EPD API for rows, `get-email` for thread facts) — never drafted from recall, assumption, or the current task's context. If the recipient's ask is ambiguous ("新的 plan", "上次的课"), resolve the ambiguity against the system of record first; if it cannot be resolved, ask the user before drafting.
2. **A forward's note must agree with the forwarded email.** The note's referents and the attached thread's subject/content describe the same thing — a note pointing to one row under a forward whose subject names three different rows is a contradiction to resolve before presenting, not after sending.
3. **Corrections contain only the correct answer.** A correction email states what IS right; it does not restate the wrong referent (even as "not this one") — every extra identifier is noise that can re-confuse the recipient.

**🔴 High findings must be highlighted, not buried.** High findings go at the **top** of the review block with the exact quoted text and the suggested fix — and the user's approval must explicitly acknowledge them ("approve and send, keep X") before sending. Presenting a high finding below the body, or sending after silent high findings, is a breach.

### 3a. Decide the thread and the command BEFORE writing a word

Two decisions come before the body, not after it. Making them mid-draft is how a reply ends up in the wrong thread, or a correct body goes out with the wrong recipient list and has to be re-sent.

**Decision 1 — same thread or new?**

| Question | Same thread | New message |
|---|---|---|
| Is this the **same subject and same records** as the earlier mail? | yes → reply/redirect | |
| Is it a **different change** that merely belongs to the same portfolio? | | yes → compose |
| Will the reader need the earlier mail's context to act? | yes → keep the thread | |

Both are legitimate, and the user decides when it is not obvious — **ask before drafting**, not after, because the answer changes the subject line and the recipient set. Never assume "it's all the same topic, so the old thread will do": a thread whose subject names three plan rows becomes actively misleading when the body talks about three different rows.

**Decision 2 — which command?** Read `assistant_brain/skills/outlook_com_skill/SKILL.md` (Sending Strategy and the per-command sections) before choosing. The command table below is a summary, and the skill is the authority on what each command can and cannot do — notably that `reply` can only **add** recipients, so any request to **drop** someone from an inherited To/CC requires `redirect`, not `reply`.

| The user says | Command |
|-----------|---------|
| "回复" / "reply" (no recipient named) | `reply` — reply-all: everyone in To + CC (excluding self) |
| "回复给发件人" / "只回他/她" / names the sender alone | `reply --only` |
| "回复给 X" (only X — inherited recipients must be dropped, keep the thread) | `redirect --to X` |
| "回复时加上/抄送 X" (add someone on top of everyone) | `reply --to X` / `reply --cc X` |
| "转发给 X" (new audience that needs the thread as context) | `forward` (add `--no-attachments` for heavy/irrelevant attachments) |
| New topic, or a separate change, no thread context needed | `compose` (with `Re:` subject if continuing a topic) |

**Default wide, narrow on explicit words only.** An unqualified "回复" always replies to all To + CC — never silently downgrade to `--only` or drop recipients based on the reply's content or your judgment of who "needs" it. Narrowing the audience happens only when the user's words name the narrower audience. If the user names a command, check it can do what they asked; if not, explain and ask before substituting.

**State both decisions in the presentation.** The Action Type line already names the command; add one clause saying whether the thread is being kept and why (`Reply — same thread`, `Redirect — drops the original CC`, `Compose — new subject, the change is separate from the thread named in the subject`). The user approves a send path, not just a body.

**Present the draft in the two-stage flow.** Stage 1 — every draft (first or iterated) is presented as: Action Type, To/CC, Subject, the complete body (every paragraph shown in full — the user reviews by reading what is presented, so anything truncated or summarized is effectively unseen), ending with exactly two options:

> **[review]** — run the rulebook review on this draft (🔍 findings with 🔴 high items highlighted)
> **[revise]** — give feedback and iterate (stays in stage 1)

Stage 2 — after the user has requested a review at least once on this draft version, the presentation offers three options:

> **[review again]** — re-run the review on the current draft (e.g. after accepting/considering findings, or to double-check before sending)
> **[revise]** — give feedback and iterate (returns the draft to stage 1: the changed version must be reviewed again before send is offered)
> **[approve and send]** — send this reviewed draft

**Command language:** the options are always displayed in English, and the user may invoke them in either English or Chinese — treat "审查"/"review" (and "再次审查"/"review again"), "继续修改"/"修改"/"revise", and "同意发送"/"发送"/"approve and send" as the same commands. When presenting, show the English labels (optionally with the Chinese hint in parentheses when the conversation is in Chinese).

**Record each stage as you go:** mark the draft file `presented` when stage 1 is presented, `reviewed` once a review has been produced for the current text, and `approved` only after the user chooses "approve and send" — step 4 holds the commands and what the marker does and does not mean.

**Findings persist across iterations.** Once a review has surfaced a 🔴 or 🟡 finding, it stays visible in every subsequent presentation of that draft — with its current disposition — until it is closed one of exactly two ways: (a) the draft was actually changed so the offending text no longer exists (finding marked resolved), or (b) the user explicitly gave a reason to keep it (finding marked accepted: "X 保留 — user: <reason>"). Re-wording that doesn't remove the underlying content, or a new edit that reintroduces the same pattern, reopens the finding. Findings never silently disappear between rounds — a finding absent from a later presentation must mean it was resolved or accepted, and the presentation shows which.

"approve and send" is only a valid send authorization for a draft whose current text the user has seen reviewed. Never offer "approve and send" on a version that has not been reviewed in its current form.

### 4. Check the draft's recorded state (deterministic gate)

Approval is recorded in the draft file, not only in the conversation, so it is still readable after a restart or in a new session. Every `outbox/` draft carries one machine-readable line in its header:

```html
<!-- draft-state: presented -->
<!-- draft-state: reviewed -->
<!-- draft-state: approved approved_at: 2026-11-04T13:20:00+08:00 -->
```

```
py -3 assistant_brain/scripts/draft_state.py mark <outbox-file> presented|reviewed|approved [--at ISO]
py -3 assistant_brain/scripts/draft_state.py check <outbox-file>
```

**When to mark:** `presented` when stage 1 is presented; `reviewed` when a review has been produced for the *current* text (a revision moves it back — re-mark it); `approved` the moment the user chooses "approve and send". Marking is a record of what already happened, never a step that manufactures permission: **never mark `approved` before the approval exists.**

**Run `check` immediately before the send command, every time.** Its outcome is deliberately asymmetric, because this gate sits on the send path:

| `check` result | Meaning | What to do |
| --- | --- | --- |
| exit 0, "is approved" | The file records an approval | Send — but only if this turn's approval is for this exact text |
| exit 1, "BLOCK … only 'presented'/'reviewed'" | The file says it was never approved | **Do not send.** Present the draft with its review again and get an explicit choice — or, if the version is genuinely approved but the marker is stale, re-mark it `approved` first and re-run `check` |
| exit 0, "ALLOW with warning" | No file, no marker, or an unreadable state | Send, and say so: tell the user the approval could not be verified from the file |

**A warning is not a pass to skip the step.** "No marker" is exactly the state of a draft written by hand or before this gate existed — it passes so that a missing file can never block an email the user approved. It does not turn the send gate into a formality: the rule that governs sending is still "approve and send" on a reviewed draft, and `check` only adds a deterministic second opinion.

**Never edit the marker by hand to get past a BLOCK.** The only legitimate way to reach `approved` is to actually obtain the approval.

### 5. Send only after a reviewed draft is explicitly approved

The send gate: the user chose "approve and send" on a draft that was presented together with its 🔍 Review in the rulebook's locked format. "Do it" / "发送" before a draft exists means *start drafting*, not send. If the user asks for anything else first (e.g. "update the task file"), do that, re-present the final draft with its review, and wait for a fresh choice. Before sending, check the draft matches every requested change and nothing extra. **Every 🔴 finding still open (not resolved, not accepted with a stated reason) when the user approves must be explicitly accepted by the approval** ("approve and send, keep X") — approval that is silent over an open high finding is not a valid send authorization.

**An answer to a side question is never a send authorization (added 2026-11-06, after the Connie-reply incident).** When a presentation carries a side question alongside the options (e.g. "cc 里加不加 Connie？"), the user's answer to that question ("好的", "加上", "可以") resolves **only the side question**. It is not a choice among [review again] / [revise] / [approve and send]. After applying the side answer, re-present the changed draft with its review and the three options, and wait for an explicit option choice. Valid send authorization is an explicit "approve and send" / "同意发送" / "发送" **choosing the option** — a bare "好的" / "ok" / "好的就这样" in reply to a detail question must never trigger the send command. When in doubt, present again; one extra round trip is always cheaper than an unsanctioned send.

**Body transport:** the root agent wrote the HTML body to the `outbox/` file; pass it with `--body-file`. Never put body text in a shell command string: Bash/PowerShell expand `$60` into `0`. The CLI deletes the file after a successful send and keeps it on failure.

**After sending — verify, then record.** A printed EntryID is a claim, not proof. Three steps, in this order:

1. **Read it back:** `get-email <entry_id>`. Confirm it opens and that the To/CC list is what you intended. A send that reported success has landed with the wrong recipients before.
2. **Check for a missing EntryID:** the printer (`_print_sent_entry_id`) retries for ~30 s and then prints `Warning: sent EntryID lookup did not find a new matching Sent Items entry.` while still exiting 0 — so a send can succeed with no ID and no visible failure. If the warning appears, find the message with `find-recent --folder "Sent Items"` before recording anything.
3. **Record it:** add the `[email-out]` timeline entry with that EntryID (see Record Email in Task).

**If the same subject was sent twice, the read-back is the only way to tell the messages apart.** Two sends minutes apart produce two Sent Items rows with the same subject; the EntryID from step 1 is what makes the timeline point at the right one (seen 2026-11-18: two replies to the same thread 2 minutes apart, one recalled).

**An interrupted send may already have gone out — check before retrying.** If a send is cancelled or times out, the message can still be in Sent Items: the command dies after `Send()` returns but before it prints the EntryID, so no ID and no warning appear, and the draft's state marker may sit at whatever it was when the interruption hit. `find-recent --folder "Sent Items"` is the only evidence. Two identical sends minutes apart are visible to every recipient (measured 2026-11-18: a cancelled send landed at 11:25 and the retry at 11:27, both to the same person).

### Batch forward

Recipients come from a CSV with an `email` column and go out as BCC. The body is drafted and reviewed like any other draft (the recipient list is the CSV audience, classified as external unless known otherwise). Show the body plus the recipient source and count as the draft; after approval run `batch-forward` with `--body-file`.

---

## Meeting Invites (teams_web_skill sends · outlook_com_skill cancels)

**Triggers:** "create a meeting invite", "calendar invite", "send an invite", "schedule a call with X", "建会议邀请", "发会议邀请", "约个会", "安排 Teams 会议", "取消这个会议"

A meeting invitation is an outgoing email for approval purposes: same review rulebook, same send gate, same "never send without an approved reviewed draft" rule as a reply or a compose. What is different is **which skill does it**.

| Operation | Skill | Why |
|---|---|---|
| Create the meeting **and** send the invite | `teams_web_skill` | Only a browser session makes the server mint a Teams join link; COM cannot (`IsOnlineMeeting` stays False here) |
| Cancel an invitation | `outlook_com_skill cancel-invite` | An outgoing message with an existing review path; acts on the item Outlook holds |
| Delete a calendar item | `outlook_com_skill delete-appointment` | Local only; a live meeting needs `--force` |
| Accept / decline an invite you received | `outlook_com_skill respond-meeting` | Inbox work; must not depend on a browser session |

### Steps — creating an invitation

1. **Draft and review first, then build once.** The user decided against leaving an unsent draft in the calendar, so there is no pre-created meeting to edit: present the approval block, and only on "approve and send" run `meeting-create`, which fills the composer, verifies every field, then sends.
2. **The approval must say the join link is not visible yet.** It is minted by the server at creation, so the approved text cannot contain it. An approval that hides that fact is a blind approval.
3. **Run it attended.** Each new browser session needs the user's IBM w3id passkey, and headless cannot complete that step (measured 2026-11-12: `serve --headless` stops at the login page). Schedule it while the user is at the machine, not as an unattended job.
4. **Verify against the stored event, never the composer.** The composer header mirrors what was typed even when the stored value differs; `outlook_skill.py list-calendar --days N` reads what actually landed.
5. **Check `Sent Items` before retrying anything that reported failure.** A run can report `sent: false` while the invitation has already gone out (the "creating a Teams meeting" modal keeps the composer on screen after the send completes — observed 2026-11-12). Two invitations to one meeting is visible to everyone invited; the sent folder is the only reliable evidence.

**Time zone gotcha:** while the account calendar zone was India, every typed time was stored 2 h 30 min later (typed 09:00 → stored 11:30), because the composer interprets times in the account zone. Fixed in the account settings. If times come back uniformly shifted, check the account calendar time zone before touching the code.

### Technical rules for the COM fallback (each one cost a debugging round)

Use these only when `teams_web_skill` cannot run (no browser, or the passkey cannot be completed). The fallback creates an **unsent** meeting with COM, the user inserts the Teams link by hand, and the invite is reviewed and sent afterwards.

**Times: pass a tz-aware datetime whose UTC image equals the desired local clock time.** A naive datetime on `AppointmentItem.Start` gets the local offset subtracted twice — pywin32 converts it to UTC, then Outlook treats the value as local — so `datetime(2026, 11, 4, 14, 0)` on an Asia/Shanghai host stores **06:00**. Correct:

```python
from datetime import datetime, timezone
appt.Start = datetime(2026, 11, 4, 14, 0, tzinfo=timezone.utc)  # = 14:00 Asia/Shanghai
appt.End   = datetime(2026, 11, 4, 15, 0, tzinfo=timezone.utc)
```

**Verify times by read-back, never by repeating what was assigned:**
- `item.Start` renders the value as if UTC — its clock time must equal the intended **local** time;
- `item.StartUTC` is the true instant — it must equal local minus the offset;
- `outlook_skill.py list-calendar --days N` shows what the calendar actually displays.

**Never overwrite `Body` once a Teams link is present.** The Teams block is rich text with hyperlinks; assigning `Body` flattens it, and `HTMLBody` may not be settable at all (dynamic dispatch raised `AttributeError: Item.HTMLBody` on an appointment here). Edit text through the Word editor and touch **only the paragraphs above the block**:

```python
editor = item.GetInspector.WordEditor
paras = editor.Paragraphs
rng = paras.Item(i).Range     # i located by matching paragraph text, never hard-coded
rng.MoveEnd(1, -1)            # exclude the paragraph mark
rng.Text = "replacement paragraph text"
```

The Teams block begins at the `____…` separator paragraph; everything above it is the editable body.

**`Inspector.Close()` takes `OlInspectorClose`, where `olSave = 0` and `olDiscard = 1`.** Passing `1` silently throws away every Word-editor edit made in that window — the classic symptom is "the editor shows my text but the stored body never changes". Use `inspector.Close(0)`, or better, finish edits and close with 0 so no stale window survives.

**Verify against the stored item, not the editor.** Re-read with `ns.GetItemFromID(entry_id)` (or re-scan the folder) and compare the body there; the editor can display text the item has not committed.

**An open inspector owns the item.** If a window is already open for the draft, edit through `Inspector.CurrentItem` — resolving a separate copy from the Calendar folder and saving it can write a stale version.

### Sending and verifying

Before `Send()`, assert and abort on failure: exactly one matching item; correct `Start` and `StartUTC`; join link present in the body; every recipient `Resolved`; zero open inspectors. Sending is irreversible.

`MeetingStatus` alone does **not** prove delivery — an organizer's meeting is `olMeeting` (= 1) both before and after sending. After `Send()` confirm by:
- **Outbox empty**,
- **Sent Items** newest-first contains the item with `MessageClass = IPM.Schedule.Meeting.Request`,
- the sent request's `Recipients` list matches the intended To list (the organizer is not in it, though they appear in the draft's `RequiredAttendees`).

### Notes

- The organizer is added to `RequiredAttendees` when the draft is created — don't count them as an invitee, and don't report a recipient count that includes them.
- Check attendee availability before promising a slot: `outlook_skill.py check-availability <emails…> --date YYYY-MM-DD --interval 60`.
- Record the sent invitation as an `[email-out]` timeline entry with the **Sent Items EntryID** (see Record Email in Task) and mark the matching ask complete.
- Reference implementation of the fallback loop: `adhoc/create_aiops_scoping_draft.py`, `adhoc/commit_edits_olsave.py`, `adhoc/send_aiops_invite.py` (one-off scripts; copy the pattern, don't import them).

### Cancelling or deleting afterwards

```bash
py -3 assistant_brain/skills/outlook_com_skill/scripts/outlook_skill.py cancel-invite "<entry_id>" --dry-run
py -3 assistant_brain/skills/outlook_com_skill/scripts/outlook_skill.py cancel-invite "<entry_id>"
py -3 assistant_brain/skills/outlook_com_skill/scripts/outlook_skill.py delete-appointment "<entry_id>" --force
```

- `cancel-invite` sends the cancellation notice **and** removes the organiser own copy. Sending alone is not a cancel: the copy stays with `MeetingStatus` still `olMeeting` (measured 2026-11-12), so the meeting looks alive in the user calendar after they were told it was cancelled.
- Cancelling is an outgoing message: show who gets the notice before running it, and treat the notice as you would any email to those people.
- `delete-appointment` notifies nobody. It refuses a live meeting unless `--force` — that refusal is what caught the half-finished cancel above.
- Both print the subject, time and invitee list they resolved, accept `--dry-run`, and go through the EntryID guard, so a truncated or invented EntryID never reaches MAPI.

---

## Email Sync

**Triggers:** "email sync", "sync emails", "check email", "check new email", "邮件同步", "同步邮件", "查看邮件", "查看新邮件"

Deterministic scripts fetch, validate and apply; two classifier subagents make the semantic decisions — one decides what each email means for a task, one audits the ask lists those decisions left behind. The root agent runs step 1, spawns both subagents, and runs steps 5-8; steps 3 and the apply half of 4 happen inside those subagents.

**The sync is delivered as one message.** Steps 1-6 run silently — the user hears nothing until the gate at step 6 exits 0 — and step 7 sends the summary once. A sync that produces a summary followed by corrections has failed, even if every correction was right.

**Why two subagents.** The classifier works from each task's timeline tail: it decides which task an email belongs to and what to record. The ask reconciler works from each task's full Asks section and asks whether the new mail makes that list wrong. Those are different questions, and keeping them in one agent is how an email that answers an outstanding question gets filed as "already covered" while the ask list keeps claiming the question is open (2026-11-11). Do not merge them, and do not do the reconciliation yourself in the root — a "re-read the tasks" step in the root is the first thing to be skipped under pressure.

1. **Fetch once.** Run `py -3 assistant_brain/scripts/run_email_sync.py [--days N]` exactly once with desktop/elevated execution directly, not the normal sandbox. Select that execution mode before starting the command; never launch it in the sandbox and retry after a timeout. Lookback defaults to the time since the last successful fetch (max 30 days). An empty result is valid — continue. If it fails, stop and report the error; don't retry or fall back to an old snapshot, because the classifier would then apply stale mail. **Concurrent callers wait, they don't fail:** when another agent is already syncing, the script prints `Another email-sync fetch is running (…)` and blocks up to `--wait-timeout` (default 240 s) before proceeding, so give the call a timeout longer than that and never re-run it in parallel to "save time" — two live syncs would still serialize, and the second one's mail would be classified twice. Don't run it for targeted searches, replies, or the dashboard; a new explicit sync request later gets a new fetch.
2. **Classify.** Spawn exactly one `email-classifier` subagent (SOP: `assistant_brain/agents/email-classifier.md`). It reads the snapshot, decides which task each email belongs to, writes `latest-plan.json`, runs `email_sync_apply.py` once, and writes `latest-mail-notes.json` — the per-mail one-liners and create-task decisions the summary will render. It returns `CLASSIFY_READY: updates=N ignored=N unresolved=N`. It never fetches mail, never edits task files directly, and never writes a summary.
3. **Apply, first pass — done by the classifier at the end of step 2.** `email_sync_apply.py` validates the plan (schema, snapshot identity, every review email has an outcome, no history tasks, EntryIDs from the snapshot, one update per task+email, every ask ≤300 chars) and writes all changes atomically, including the `<!-- email:... -->` / `<!-- conversation:... -->` markers. It also records, per touched task, `asks_before` and the timeline lines it added — the summary's change display is diffed from those, never from the plan.
4. **Reconcile asks.** Spawn exactly one `ask-reconciler` subagent (SOP: `assistant_brain/agents/ask-reconciler.md`) with the tasks the apply touched. For each of those tasks it reads the **complete Asks section** plus the bodies of that task's emails, and asks three questions: does the mail answer something I am waiting on (→ close), answer something I owed (→ close), or create a new obligation (→ add, one task only, ≤300 chars). It writes `latest-ask-plan.json` and applies it with `email_sync_apply.py --asks-only`, which writes `latest-ask-applied.json` rather than overwriting the classifier's report, and rejects any plan that touches timeline, fields, tags, contacts, RACI, notes, ignore or unresolved. It returns `ASKS_READY: audited=N changed=N added=N closed=N`. **Every task the plan touched must appear in its `evaluated_tasks`, including the ones with no change** — that list is what makes "checked and unchanged" distinguishable from "not checked".

   **An obligation already on another task is not a new obligation.** Before writing an ask, the reconciler must be able to point at the sentence in the audited email that assigns it and at the person as the mail spells them. When the mail is attached to task A but the obligation belongs to task B, or to no active task, the correct outcome is **not mine** in its report — never an ask on A under a person A's thread never mentions. On 2026-11-21 an AIOps email naming only Sunit Kumar became "⏳ WEI WANG: Ask the Global/Inventory team whether there is a Service Provider (SPO) alternative…" on T166, a badge task with no AIOps scope; the summary presented it as a real wait on a person who was never in the thread.
5. **Render, once.** The summary is rendered after both applies so the ask verdicts are in it; it is a pure function of (applied state, notes sidecar), so nothing is lost by rendering late.

   ```text
   py -3 assistant_brain/scripts/email_sync_summary.py --tier concise --output-file assistant_brain/sync_results/latest-summary-concise.md
   py -3 assistant_brain/scripts/email_sync_summary.py --output-file assistant_brain/sync_results/latest-summary-full.md
   ```

6. **Verify — the relay gate.** Run the gate and require exit 0 **before** the user sees anything:

   ```text
   py -3 assistant_brain/scripts/email_sync_verify.py
   ```

   It checks, from disk: the applied reports exist and carry this snapshot's `snapshot_id`; every review email has exactly one outcome; every touched task is in the reconciler's `evaluated_tasks`; **no task holds two open asks for the same obligation**; both summaries exist and contain no surviving `{{placeholder}}`; a `📥 Needs your decision` block exists whenever anything is unresolved.

   While it exits 1, the run is not finished — **do not relay any part of it**, not even "the sync is running". Fix the reported problem and re-run the gate; repeat until it exits 0. `note:` lines are informational (e.g. ignored/filtered mails that appear only in the full tier) and do not block.

   **What the gate exists to stop (measured 2026-11-18).** The summary was relayed, then two correction messages followed: the reconciler had re-added an ask the classifier had already written, and the surviving wording named the wrong recipient. The user read three messages and reconciled them by hand. Every fact needed was already on disk — the check simply ran *after* talking instead of before. The gate makes "before" the only order.
7. **Relay once, and only once.** Read `latest-summary-concise.md` and pass it to the user **as-is and in full** — that is the default output, because the full rendering is tens of KB and does not get read.

   **The relay is one message, and it is final.** Do not narrate progress ("fetching…", "classifier is running", "applying now") to the user during the run, and do not follow the summary with corrections, addenda, or "one more thing" messages. If the gate passed, everything the user needs is in that one message. Anything that would have been a correction belongs in the gate's problem list *before* relaying — a post-relay correction is not a recovery, it is the failure this gate is meant to prevent.

   The only text around the summary is a short account of what changed *outside* the rendered file when that is genuinely not in it (e.g. a hand edit), stated inside the same message.

   `latest-summary-full.md` stays on disk for lookups — offer it ("show me the full sync") rather than pasting it unprompted.
8. **Report what changed, not just that something did.** The concise summary is the record: `➕` marks a new ask, `✖ 已关闭` lists the ones this sync closed, and each carries the `#N` of the email behind it when a plan attribute it. If the user asks "what did you change", answer from those lines.

**Stall recovery (known model failure mode).** A classifier subagent sometimes stops mid-run: the model (served via the LiteLLM proxy) emits a tool call as literal text (`call:...Bash{...}`) instead of a real tool invocation, the turn ends, and the "completed" notification carries narration instead of `CLASSIFY_READY` / `ASKS_READY`. Random, not payload-size-dependent. This signature applies to **any** subagent. When it happens, don't restart the run — check ground state first: `latest-applied.json` (did the classifier's apply succeed?), `latest-mail-notes.json` (are the one-liners written?), `latest-ask-applied.json` (did the reconciler's apply succeed?), and the rendered summary (does it validate?). Resume the **same** agent with a targeted "continue from `<pending step>`" message; if the applies and the summary all validate, skip the resume. For other subagents the same rules hold: read the transcript/output before restarting (an embedded `call:` in the final message means the turn died mid-action), check the artifacts on disk, and resume the same agent rather than restarting. Prevention: prefer Write-tool script files over giant `py -3 -c` one-liners, and make large outputs file-based with a short pointer message.

After sync, `PROCESS_WORKFLOW.md` can suggest next steps and flag stale tasks (P1 > 3d, P2 > 7d, P3 > 14d).

---

## Record Email in Task

For task-related emails outside sync (e.g. after sending, or when the user shares one). Record only key emails — a new milestone, decision, ask, deadline, or status change; skip pure FYI and acknowledgements, and don't re-record an event the timeline already has.

1. Read the full email with `get-email` — for `[email-out]` entries especially, summarize the actual body, not the subject.
2. Add one timeline entry per event, using the email's own sent/received time (not the current time), ending with `<!-- email:ENTRY_ID -->` and `<!-- conversation:CONVERSATION_ID -->` when available:
   ```markdown
   - **Tue Mar 03, 2026** [email-out] Reply to Beng: confirmed approval <!-- email:BBB... -->
   ```
   EntryID markers go on timeline lines only, never on `## Asks` items, which stay clean for planning.
3. Extract signals into the task:

| Signal | Examples | Write to |
|--------|----------|----------|
| Decision | "approved", "agreed to proceed", "批准" | Timeline `[decision]` |
| Ask owed by me | "could you confirm by Fri", "请确认" | Asks > My Actions + Timeline `[ask]` |
| Ask owed to me | "I'll wait for your reply", "等你回复" | Asks > Waiting on Others + Timeline `[ask]` |
| Commitment by me (sent mail) | "I'll send the list", "我来处理" | Asks > My Actions + Timeline `[ask]` |
| Deadline | "due May 20", "5月20日前" | `**Due:**` + Timeline `[deadline]` |

Write these without asking first, then tell the user exactly what was written (each ask, decision, deadline, field change). If the email doesn't say who is responsible for an action, ask rather than guess an owner. Follow `TASK_WORKFLOW.md` → Update Task for the metadata review and validation.

---

## Embedded Images

When an email shows `🖼 Embedded images (N)`, it may hide key content if the subject mentions approval/confirm/quote/invoice/contract (批准/确认/报价) or charts/data, the sender is an approver, or filenames look like scans/screenshots. Then add `💡 Embedded images may contain key info — shall I check?`; on yes, `get-email` saves the images and you can read them. `get-email` marks each image inside the body where it sits (`[🖼 image 1/2 → <path>]`), so read the marker's neighbourhood first: an image under someone's sentence belongs to that message, and in a thread that tells you who sent the screenshot and what it answers. Ignore signatures, logos, and small `image001.png`-style banners.

---

## Geo

Group output by the task's `**Geo:**` field, never by company or brand (a PETRONAS task with Geo: China belongs under China). For matching only: `@ph.ibm.com` → Philippines, `@cn.ibm.com` → China, `@in.ibm.com` → India; "FNC China"/"CIC China" → China, "FutureNow Center Philippines"/"ASEAN" → Philippines, "CIC India" → India.

---

## Follow-Up on Stale Tasks

**Triggers:** "follow up", "催办", "chase", "nudge", "提醒一下", or with a task ID ("follow up T###").

1. Run `py -3 assistant_brain/scripts/followup.py [--task T###]` (with `--task`, the stale threshold is skipped). It returns JSON: days inactive, priority, threshold, waiting-on and owed-by-me items, process step, suggested recipient.
2. Present:
   - None: `✅ All tasks are active — nothing needs follow-up.`
   - Otherwise, sorted by priority then days inactive:
     ```
     ⚠️ {N} tasks need follow-up:
     1. [T###](path) {Title} — {days}d stale ({priority}, threshold {threshold}d)
        📥 Waiting on: • {person}: {ask} ({days_waiting}d)
        📤 I owe:      • {person}: {ask} ({days_pending}d)
        🔄 Process: {process_step}
     ```
     Show every item in `waiting_on` / `owed_by_me` (omit empty lines). "Stale" is task inactivity, "overdue" is the task Due date, "ask age" is per item — don't apply a task's overdue status to individual asks. When `action_type` is `owed_by_me`, the suggested recipient is the person I owe.
3. For each task the user picks, read the task file and the target thread (`get-email` on its timeline EntryID), then draft via the Send Flow — usually a `reply` on that thread. Recipient: `suggested_recipient`, else `contacts.md`. Tone by RACI role: decision maker — brief and outcome-focused; process contact — cite the step/PO/ticket; vendor — cite the contract/order; peer — friendly. Content: what we're waiting for, how long it's been, the specific ask.
4. After an approved send, add `[email-out] Follow-up sent to {person} re: {ask}` with the printed EntryID to the timeline.
