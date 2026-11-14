# Taskboard Brief — how the board is read back to the user

> **Single definition.** Every taskboard relay follows this file: "今天还有什么工作", "今天的任务", startup, any view of the board. The prompt links here; no other file restates the shape.

## The job

The script prints facts. The brief explains them. The user needs three things that the raw listing does not give:

1. **日期** — when this is due, when the event is, how many days left
2. **人** — who is holding it up, who I owe
3. **干了什么** — the history, so the current state makes sense

And one thing the sheet cannot show at all: **the relationship between 等 and 我欠**. A "我欠" line that is stuck because of a "等" line must say so, beside it. Read apart, the user sees a list of things they are late on and cannot tell which lateness is their fault.

## The block

One block per task. Blank line between the parts — never pile them together.

```
**T158 · IBM CP4I Solution Training** — 11/12 开课，剩 8 天

⏳ 等｜Pei Qiang Liu / Roxy Zhao：高级课方向（10/21 提出，至今没回日期）

🎯 我欠｜和 NaRen 定班级设置（10/23 到期）—— 卡在上面那条，一直没动

📋 历史｜
- 9/29 EPD 1037483 零成本批准，NaRen 任 LDM
- 10/8 发邮件给 Pei Qiang Liu 要 11 月日期、讲师、10 人名单
- 10/12 Bo Chen 拒绝当讲师（项目忙）→ 转推 YourLearning 自学方案
- 10/13 Pei Qiang Liu 接受自学方案，但说要「项目经验」内容
- 10/15 brief 5026158 批准、课程定 11/12；发邮件请 Pravin 恢复课程代码
- 10/16 GBS21903 恢复，回 NaRen 课程代码
- 10/21 和 Pei Qiang Liu 通话改方向：2025 年已讲过 L1/L2，要做高级课

➡️ 下一步｜问 Pei Qiang Liu：做还是取消
```

## The four parts

**Heading line** — `**T{id} · {title}**` then `—` and the real date, not the task's `Due` (that is the quarter boundary shared by every delivery): the class day, the meeting, the submission. Say how many days are left.

**⏳ 等** — one line per person holding the task up: who, what they owe, **since when, and how many times it has been chased**. The chase count is what shows the user is not the problem. Omit when nothing is awaited.

**🎯 我欠** — one line per thing the user owes: what, the date it was due, and **which 等 line it depends on**. This is the part that matters most; if it cannot move until someone replies, say that on the line.

**📋 历史** — the timeline, oldest first, one line per event written as `M/D 做了什么`. All entries, not a sample. This is the part that lets the user recognise the task without opening the file.

**Each history entry starts with `- `.** A run of bare lines collapses into one paragraph in Markdown — the reader then sees a wall instead of a timeline. The bullet is what makes each date its own line.

**➡️ 下一步** — the single action, and the person. If the honest answer is "this cannot move until X replies", say that instead of inventing an action.

## Icons

Five, and only these five. They mark the part, not the emphasis.

| Icon | Part |
| --- | --- |
| ⏳ | 等 — someone owes me |
| 🎯 | 我欠 — I owe |
| 📋 | 历史 — what happened |
| ➡️ | 下一步 — the action |
| 🔴 | the heading, when something is late |

## Rules

- **Always the id with the title.** `T158 · IBM CP4I Solution Training`. The id is for the user to say next time; the title is for them to recognise it now.
- **Blank line between parts.** A block that runs together is a wall.
- **No emphasis beyond the heading.** No bold dates, no blockquotes, no nested bullets.
- **Dates as `10/21`, `11/12`.** Day-first, no year unless it differs from this year.
- **Chinese prose, original identifiers.** Task ids, course codes, brief numbers, plan rows, names stay as they are.
- **Lead with the tasks that have a decision to make.** A task awaiting a reply with nothing the user can do belongs at the end, one line, or under a closing "等别人" heading.
- **Never a bare task id.** Never a block with no 下一步.
