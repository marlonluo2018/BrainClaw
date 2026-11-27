---
description: The review rulebook for outgoing BrainClaw email — screening table, deliberation classes, severity rules, and the locked output format. Applied by the root agent as a mandatory self-review before every draft presentation.
---

# Email Review Rulebook

This is the **rulebook** for reviewing every outgoing email draft before it is presented to the user. The root agent applies it as a self-review (see `EMAIL_WORKFLOW.md` Send Flow step 3). It is deliberately written as a checklist with a locked output format: working the table line by line is what removes the drafter's blind spot — a review that "reads the draft and feels it's fine" is not a review.

The review's findings are **advisory**: they ride along with the presented draft so the user approves with full information. The user's explicit decision overrides any finding.

## Review procedure

1. Read the body file completely, plus the task file when the email is task-related (it is the source of truth for what is established fact vs. internal reasoning).
2. Classify every recipient (To + CC): **L&K internal** (L&K / Delivery Shared Service / operations roles), **IBM non-L&K** (BU leaders, requesters, EMs, GM, finance, procurement), or **external** (any non-@ibm.com address or vendor). The strictest class on the thread sets the screening bar.
3. Run the scanner: `py -3 assistant_brain/scripts/screen_outgoing_body.py <body-file> --subject "..." --json` — treat its findings as input to this review, not the verdict; anything it flags that your semantic pass clears still appears as 🟡 "scanner flag, cleared for this audience". **Every finding the scanner returns must appear in the output with a disposition** (fixed, or cleared with a stated reason). Claiming a screening-table row as "checked clean" while the scanner reported something on it is a review failure, not a judgment call.
4. Apply the screening table (below) to every sentence of the body and the subject — including the rows that end in "no finding": the output must show the table was worked, not skipped.
5. Produce the findings in the locked output format (below).

## Screening table

| Content | L&K internal | IBM non-L&K | External |
|---------|--------------|-------------|----------|
| EPD / Class ID / PO numbers | may keep | 🔴 high unless the workflow genuinely needs it (e.g. reimbursement process) | 🔴 high (remove) |
| BrainClaw task IDs (T###) | 🔴 high | 🔴 high | 🔴 high |
| AI-assistant deliberation / attribution — see class 1 below | 🔴 high | 🔴 high | 🔴 high |
| Task-handling deliberation — see class 2 below | 🟡 low | 🔴 high | 🔴 high |
| Internal approval-route disclosure ("via SVP exception", "offcycle approval", naming the exception/override mechanism a class went through) | 🟡 low | 🔴 high | 🔴 high |
| Unconfirmed info (numbers/dates/promises without a source in the task file or thread) | 🔴 high | 🔴 high | 🔴 high |
| Internal links (w3.ibm.com, lksprod.dst.ibm.com, ibm.box.com, ibm.sharepoint.com, wolf.yourlearning.ibm.com) | may keep | 🟡 low | 🔴 high |
| Vendor company / contact names when a business requester is on the thread | 🟡 low (clear it explicitly) | 🔴 high (use company/role) | 🔴 high |
| 中文称谓 — not in `contacts.md`, contradicting Bluepage `name.native`, or not verifiable (no native name on file) | 🔴 high (use pinyin) | 🔴 high (use pinyin) | 🔴 high (use pinyin) |


> **Vendor names are scanner-detected since 2026-11-03.** `screen_outgoing_body.py` emits `vendor-name` (🔴 high) for every vendor company name and vendor contact person found in `contacts.md`. The scanner cannot see who is on the thread, so it flags them all — the review must then either clear each one on the 🟡 line with the reason ("L&K-internal only audience, no business requester") or fix the body. Never leave a `vendor-name` finding unaddressed: a business requester reading "培训机构（世达 / Coco）" learns the vendor's identity and contact from an L&K email, which is exactly the leak this row exists to prevent. Write the generic role instead ("培训机构", "the vendor", "the training provider").
| Subject-line EPD numbers / Class IDs | 🟡 low | 🔴 high | 🔴 high |
| Hand-written signature block (Mobile:/E-Mail:/Slack: lines in the body — Outlook appends the sender's signature on send, so it will appear twice) | 🔴 high (remove the block) | 🔴 high | 🔴 high |
| Contextual & business ambiguity (受众范围、流程定性、严重度放大、责任人指代不清、承诺力度、时限前置条件等歧义) — see Ambiguity Gate below | 🟡 low | 🔴 high (must rewrite with exact scope, neutral scale, and unambiguous phrasing) | 🔴 high |

### 中文名核对 — 不在 contacts.md 或核不准的，一律用拼音（硬规则，Marlon 2026-11-23）

**一条规则，没有例外：邮件里用拼音，除非这个名字已被确认。** 邮件里出现中文称谓（名字、肖老师/王工/老张 一类称呼、昵称）时，按下面三步核，任何一种不通过都**改用拼音**。

1. **抓全部称谓。** 先把邮件里所有中文称谓抓出来再逐个核 —— 不能先筛"像不像人名"，否则 肖老师、王工、老张 这类称呼会漏掉。普通中文正文（"请确认流程与审批安排"、"已和"、"件事"）要排除。
2. **查 contacts.md（登记）。** 不在 contacts.md → 🔴 `chinese-name-unregistered`，**改用拼音**。
   - `contacts.md` 只收 Bluepage `name.native` 确认过的中文名；验不了就只记拼音。
   - **一次性收件人不进 contacts.md**（文件头规则：不加一次性收件人、GAL 里能查到的人）。这类人（例如 T166 badge 学员）邮件里直接用拼音，不写中文名。contacts.md 的内容另有一套维护办法，不由邮件流程顺手写入。
3. **查 Bluepage（对错）。** 已登记的人，用收件人 Bluepage `name.native` 比对：
   - ✅ **一致** — 放行。
   - 🔴 **不一致** — 名字写错了这个人，改用拼音或改正。
   - 🔴 **Bluepage 未填 native 名** — 无法核对即视为未确认，**改用拼音**。`name.native` 是自助选填字段，实测 2026-11-23 只有 3/14 位中国同事填了。**"查不到"不等于"写错了"，但同样不放行。**

**先认人，再比名字。** 判定必须先用 contacts.md 把称谓对应到具体是谁，再比这个人的 native 名；若反过来在所有收件人里找匹配，杨娇会匹配到别人的条目，把对的人报成错的人（2026-11-23 实际发生过）。

**结果要原样写进 review。** 工具会打印 `中文称谓核对 (contacts.md → Bluepage name.native):` 区块，review 原样粘贴。跑过工具但没显示这一行的 review 视为无效 —— 用户只能批准他看到的东西。

**这一行不分受众。** 与 vendor 名不同，中文名写错就是认错了人，谁读都一样。

### The two deliberation classes

A sentence is deliberation when it exposes **how a decision was reached** rather than the decision itself. Classify which kind first, then apply the tests:

**Class 1 — AI-assistant deliberation / attribution (🔴 for every audience).** Anything revealing that a personal AI assistant participated in analyzing, deciding, or drafting: "per the assistant's analysis", "my AI tool suggested", "the summary I generated", or references to task-management machinery the user alone would not write ("my task file notes...", "per my records, hold pending..."). Markers: language that treats the BrainClaw system (task files, Asks, timelines, the assistant) as a participant or source. Revealing a private AI workflow in business correspondence is never acceptable to any recipient.

**Class 2 — task-handling deliberation (🟡 for L&K internal, 🔴 otherwise).** Human-to-human internal discussion that shaped how the work is being handled: input from colleagues/managers/approvers, options weighed, sequencing logic. Apply these tests in order; the first hit decides:

1. **Does it name who influenced the outcome inside the approval/consultation chain?** — "per Hong Yang's suggestion", "George asked us to", "per Marlon's hold instruction" → deliberation. (Task-file Asks/Timeline language like "per Marlon:" is the strongest marker — that phrasing exists only in our internal records.)
2. **Does it narrate options or process before the conclusion?** — "we considered internal SMEs but they were unavailable", "we evaluated postponing to Q1", "first we'll X, then depending on Y" (internal sequencing logic) → deliberation.
3. **Does it bleed from the user-assistant drafting dialogue (Turn-context bleeding / 无端反向解释)?** — Answering an objection raised by the user during drafting rather than something the recipient asked ("11月底不安排实际上台授课", "本次只是临时方案不需要担心", "我们并不是要立刻开班"). Test: *Did the recipient ask about this topic in the thread?* If the recipient never brought it up, explaining why we are *not* doing it is unprompted defensiveness that leaks internal hesitation and deliberation → 🔴 high for non-L&K/external, 🟡 low for L&K internal. Rule: state positive requirements only; drop unprompted disclaimers.
4. **Does it attribute the request's origin or motive?** — "this training was requested because the AO team lacks...", "the vendor was chosen after we compared..." → deliberation when the motive/selection reasoning is ours, not the recipient's own.

**Rewrite direction for both classes**: keep the conclusion, drop the reasoning chain — "per Hong Yang's suggestion all spend goes through Andrew" → "all spend actions go through Andrew for approval"; "we considered SMEs but they were unavailable" → "internal SMEs are currently unavailable".

**Approval-route disclosure is its own row, not class 2.** Phrases like "approved via SVP exception", "through offcycle approval", "by GM exception" disclose the internal approval mechanism a class went through — an override route that exists only because normal governance didn't apply. Even when no influencer is named and no options are narrated (so the class-2 tests miss it), the route itself is internal information: it tells the recipient this spend was not normally approved, which can weaken the requester's position in vendor negotiations and invites questions about why. Rewrite: keep the outcome only — "was approved in EPD" — unless the recipient is inside that approval chain (L&K internal / the approver themselves / procurement already engaged in the exception workflow, where it stays 🟡).

### The Ambiguity Gate (业务语境与防歧义把关)

Drafters write with full internal context in their heads, but **recipients (especially busy business leaders / BU leads) read quickly and default to the worst, biggest, or most alarmist interpretation**. An email is defective if its phrasing allows a reasonable recipient to misread the scope, the severity, or the commitment.

Every draft must pass the **Seven Ambiguity Stress Tests** before presentation: three misreading tests (scope, severity, actor), two commitment tests (certainty, preconditions), one comprehensibility test, and one catch-all worst-case reading. The gate applies at **both drafting and review** — vague wording is caught while writing, not left for the review to rescue.

1. **Scope Inflation Test (范围受众夸大风险 — 🔴 high for non-L&K/external):**
   - **Pattern:** Bare "全员", "所有人", "all hands", "大家", "全面通知", "系统广播".
   - **Failure scenario:** The drafter meant "all 128 people in this small sector", but the BU Leader reads "全员" + official mailbox and assumes an unauthorized, company-wide blast (FNC China 2,000+ people), triggering panic that an internal drill or draft was leaked across IBM.
   - **Rule:** Never use bare universal scope words. **Every mention of "全员/all" must carry an explicit organizational qualifier**: "Distribution 部门全员", "项目组内全员", "本次试点学员".

2. **Severity Distortion Test (流程严重度失真与恐慌定性 — 🔴 high for non-L&K/external):**
   - **Pattern:** Using heavy, systemic, or dramatic words for ordinary operational friction — e.g. "组织架构变动，流程还没理顺/变动频繁/受阻", "系统故障暂时瘫痪", "机制没有落实".
   - **Failure scenario:** An ordinary temporary workaround (e.g. shared mailbox permission pending) is described using systemic words ("流程一直在变动"), leading business stakeholders to believe L&K governance has broken down or operations are in chaos.
   - **Rule:** Describe specific technical facts or actions neutrally, never systemic or organizational instability. Rewrite "组织架构变动导致公用邮箱流程还在调整落实" → "为确保大家今天下班前收到链接，本次先由我直接发出，后续统筹按公用邮箱发布".

3. **Actor & Responsibility Ambiguity (权责与动作主体模糊 — 🔴 high for non-L&K/external):**
   - **Pattern:** Passive voice ("相关审批会被推进", "会有人跟进", "相关流程在处理") or ambiguous pronouns ("我们", "他们").
   - **Failure scenario:** The recipient doesn't know whether *they* need to act, whether their leader needs to approve, or whether L&K already owns it.
   - **Rule:** State the exact acting role: "L&K 团队正在向 IT 申请公用邮箱权限", "请业务 Leader 确认", rather than vague "我们/他们/后续会处理".

4. **Commitment & Certainty Ambiguity (承诺与确定性失真 — 🟡 low, escalates to 🔴 when quoted back):**
   - **Pattern:** Hedges presented as commitments — "我们会处理", "尽量安排", "争取本周", "应该没问题", "预计下周可以", "后续会统一", "will try to", "aim to", "expected to".
   - **Failure scenario:** The drafter means exploratory intent, but the recipient reads a firm promise, screenshots it, and later uses it to hold the sender accountable ("你上次邮件说会处理的"). Follow-up friction and escalations most often originate here, not in scope misreads.
   - **Rule:** Every future-action sentence states its certainty level explicitly — "计划" vs "已确认" — or is dropped. Never let a hedge travel to a business recipient as a commitment. The scanner flags hedge + date combos ("commitment-hedge-ambiguity") as advisory 🟡; the semantic review judges whether the sentence reads as a promise.

5. **Precondition & Deadline Decoupling (时限与前置条件脱节 — 🔴 high for non-L&K/external when a date is promised):**
   - **Pattern:** A date promised without its dependency — "下周开课" (unsaid: contingent on vendor PO approval), "本周五发邀请" (unsaid: contingent on the roster being confirmed).
   - **Failure scenario:** The date lives in the drafter's head as conditional; the recipient reads it as unconditional. When the precondition slips and the date moves, the recipient's first reaction is that the sender broke a promise, not that a dependency failed.
   - **Rule:** Any dated commitment carries its precondition in the same sentence ("待名单确认后，预计本周五发出") or carries no date at all. Semantic test only — the scanner cannot infer dependencies.

6. **Vague Wording Comprehensibility (用词含糊不可理解 — 🟡 low for L&K internal, 🔴 high for non-L&K/external):**
   - **Pattern:** Words the recipient cannot act on or understand — vague descriptors ("还比较概括", "有点问题", "不太合适", "差不多就行"), unexplained jargon or abbreviations, or characterizations that don't say what specifically is missing or wrong.
   - **Failure scenario:** The drafter knows what was meant ("fill in these two columns with these specifics"), but the recipient cannot decode the ask and either replies with the same vagueness or asks a clarification round-trip, delaying the thread.
   - **Rule:** Every request states concretely what to provide or change. If a phrase needs the drafter's internal context to decode, rewrite it at drafting time — do not rely on the review to catch it.

7. **The Recipient Worst-Case Reading (收件人"最坏解读压力测试" — catch-all):**
   - **Review question:** *If the most senior recipient on this thread reads this email in 5 seconds between meetings, what is the most alarming, accusatory, or chaotic thing they could take away?*
   - If that worst-case reading is plausible from the literal wording, the draft **must be rewritten** to close that loophole before send approval is offered. This test catches what tests 1–5 miss; the named tests exist so coverage is systematic, not improvised.

Severity meaning: **🔴 high** = would leak internal information, commit the sender to something unverified, or allow a damaging misinterpretation if it reaches this audience; must be explicitly acknowledged by the user before sending. **🟡 low** = technically internal but low-risk for this audience; mention, don't insist.

## Output format

The review is only valid in this locked structure — it is the audit trail that the table was actually worked:

```
## 🔍 Review
**Audience:** L&K internal: <names> · IBM non-L&K: <names> · External: <names>
**Scanner:** <N> finding(s) — <covered below / all resolved>

**🔴 High findings** (must be explicitly accepted before sending)
- 🔴 <category> — "<exact quoted text from the body>" → <suggested fix: remove / rewrite as conclusion / confirm source>
(or "None")

**🟡 Low findings**
- 🟡 <category> — "<short quote>" → <note>
(or "None")

**中文称谓核对 (contacts.md → Bluepage name.native):** (mandatory — paste the tool output verbatim)
- ✅ `<中文称谓>` → 已登记，Bluepage 确认：<addr (native name)>
- 🔴 `<中文称谓>` → **不在 contacts.md** — 改用拼音
- 🔴 `<中文称谓>` → Bluepage 不符（在场人员：…）— 名字写错，改用拼音或改正
- 🔴 `<中文称谓>` → 已登记，但 Bluepage 未填 native 名，无法核对 — 改用拼音
(or "无中文称谓 — 不适用（规则：不在 contacts.md 或无法核对的一律用拼音）")

**Checked clean:** <list the screening-table rows worked with no finding, e.g. "EPD/Class/PO numbers; task IDs; AI-attribution; task-handling deliberation; approval-route; unconfirmed numbers; internal links; vendor names; unverified Chinese names; subject identifiers; ambiguity-stress-tests">
```

Rules for the output:

- Quote the exact offending text — the user must be able to find it in the draft without hunting.
- One finding per item; no editorializing about the draft's quality, tone, or length — this screens for information leakage, not style.
- If the scanner flags something your semantic pass clears (e.g. an internal link to an L&K-internal recipient), still list it as 🟡 with "scanner flag, cleared for this audience" so nothing is silently dropped.
- Never soften a high finding because the content was intentional in the drafting conversation — the user decides at approval time, not during drafting.
- The "Checked clean" line is mandatory: it proves the rows without findings were examined, and it tells the user exactly which leakage shapes were covered on this round.
- **The 中文称谓 / contacts 核对 line is mandatory and is copied from the tool, not written from memory.** Before presenting, run `screen_outgoing_body.py` and paste its `cjk_review_block` output verbatim — the whole point (Marlon 2026-11-23) is that every Chinese form of address in the mail is checked against `contacts.md` **and that check is visible in the review the user approves**, not hidden in a scanner line. If the block says "无中文称谓 — 不适用", say that line; do not omit the line. Any 🔴 row here is a hard block: respell in pinyin, or verify the name on Bluepage and add it to contacts.md first.
