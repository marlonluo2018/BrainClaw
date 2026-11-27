# Environment & Shell Reference

> Operational detail for the BrainClaw runtime. `assistant_brain/prompts/SYSTEM_PROMPT.md` states the *principles* (use the OS for dates; Outlook needs the desktop session); the exact commands and failure modes live here.

---

## Dates — get them from the OS, never from mental arithmetic

Date arithmetic in your head is a common source of off-by-one errors. Always ask the OS.

```powershell
# current date/time
powershell -Command "Get-Date -Format 'dddd yyyy-MM-dd HH:mm'"

# yesterday / N days ago
powershell -Command "(Get-Date).AddDays(-1).ToString('yyyy-MM-dd')"

# last Friday
powershell -Command "$d=Get-Date; $n=($d.DayOfWeek.value__+2)%7; if($n -eq 0){$n=7}; $d.AddDays(-$n).ToString('yyyy-MM-dd')"
```

Use this for every relative date the user mentions ("yesterday", "last Friday", "3 days ago", "昨天", "上周五") and whenever you write a date into a task file or an email.

**Display format:** task files and summaries use `Wkd Mon DD, YYYY` (e.g. `Tue Nov 3, 2026`). Both one- and two-digit days are valid and must parse — see `scripts/shared_config.py::_parse_date_field`. Stored values (headers, ask braces) use ISO `YYYY-MM-DD`.

---

## Outlook COM — requires the interactive desktop session

`outlook_skill.py` and every email-sync fetch drive Outlook through COM, which needs the interactive desktop. They **hang** in a background sandbox.

- Select the **desktop/elevated execution mode before the first command** for every Outlook-backed workflow.
- Never start in the normal sandbox and retry after a timeout — the retry wastes the timeout twice.
- If desktop/elevated execution is unavailable, **stop and report the environment error**. Do not fall back to a cached snapshot or a different tool.
- Other local commands (file reads, pytest, validation scripts) use the normal sandbox.

**Why it hangs (root cause, diagnosed 2026-11-03):** the workspace sandbox runs at **Low integrity** (`whoami /groups` → `Mandatory Label\Low Mandatory Level`), while Outlook runs at Medium. Windows blocks COM across integrity levels, so `Dispatch("Outlook.Application")` cannot attach to the running instance and instead launches a second OUTLOOK.EXE, which pops *"Sorry, we're having trouble starting Outlook. Only one version of Outlook can run at a time."* That modal dialog then blocks the call until the 60s CLI timeout — visually it looks like a bug in the skill.

The CLI now detects this up front: `backend/integrity.py` reads the process token's integrity RID and `backend/cli/runtime.py` refuses to spawn the child process, exiting **125** in milliseconds with an actionable message instead of hanging and leaving a dialog on the desktop. Set `OUTLOOK_SKILL_IGNORE_INTEGRITY=1` only for deliberate diagnostics.

Commands:

```text
py -3 assistant_brain/skills/outlook_com_skill/scripts/outlook_skill.py <command>
py -3 assistant_brain/scripts/run_email_sync.py [--days N]
```

---

## Browsers

- The user works in **Edge**. Never assume the user's browser state when driving Chrome, and never claim to see what is on the user's screen.
- **Chromium cannot start inside the file sandbox at all** (measured 2026-11-17). Every launch mode fails the same way: Playwright's bundled Chromium raises `PermissionError [WinError 5] Access is denied` at `asyncio/windows_events.py::_make_subprocess_transport`; Edge/Chrome `--headless=new` dies at `mojo\public\cpp\platform\platform_channel.cc` with `Check failed: Access is denied`; Edge with `--remote-debugging-port=9222` never opens the port. This is the same boundary as the Slack driver (see the `slack_web_skill` note below). Changing flags does not help — `--no-sandbox`, `--single-process`, and `--no-zygote` all fail identically. **Browser work therefore belongs to `web_app_skill`, whose daemon runs outside the sandbox** (started by the agent through `py -3`, not by a sandboxed command); loopback HTTP between the sandboxed agent and that daemon works fine (verified, plain TCP and JSON both).
- **Driving the user's Edge over CDP is not viable on this machine.** Launching Edge with `--remote-debugging-port=9222` from a sandboxed command never binds the port, and doing it by hand is fragile (Edge must be fully closed first, or the flag is ignored and the existing instance is reused). Use `web_app_skill` instead: it drives its own Chromium and stops at any login wall so the user types the credentials.
- **Every `web_app_skill` daemon restart costs a fresh w3id password + passkey login** (measured 2026-11-17). The Chromium profile and `%LOCALAPPDATA%\web-app-skill\session.json` both persist the local cookies, including session cookies — and it still lands on passkey verification, because w3id's assertion lives server-side. So: keep the daemon alive for the whole task, and debug driver changes against a throwaway page (httpbin, a `data:` URL) instead of restarting in the middle of real work. **Never start the daemon lazily "to test something".**

---

## Skills that live in their own repository

`assistant_brain/skills/*` is git-ignored in this repo ("contains separate projects"), so a skill kept there does **not** travel with a BrainClaw clone. A fresh machine has to bring it over separately.

- **`slack_web_skill`** — browser-driven Slack (renamed from `slack_browser_skill` on 2026-11-12; its state directory moved from `%LOCALAPPDATA%\slack-browser-skill\` to `slack-web-skill\` automatically on first use, keeping the login) (`SKILL.md`, `README.md`, `scripts/slack_driver.py`), its own git repo with one initial commit `9da3466`. If it is missing after a clone, clone/copy that repo into `assistant_brain/skills/slack_web_skill/`; the skill is unusable without it and there is no fallback to the official Slack API (this workspace has no Slack token).
- Local state lives outside the repo and therefore survives a clone: the skill owns its own directory `%LOCALAPPDATA%\slack-web-skill\` — the signed-in Chromium profile in `profile/` (~13 months of cookie life), `config.json` for its settings, and `slack-diagnose.png`; a profile left at the old `%LOCALAPPDATA%\BrainClaw\slack-profile` is moved there once on first use, so the login survives. A new machine starts signed out — run `py -3 assistant_brain/skills/slack_web_skill/scripts/slack_driver.py login` once, with the user typing their own SSO credentials in the window that opens.
- **Slack 收件人地址永远查,不拼。** 从 contacts.md 或任务文件取地址;按人名拼邮箱必错(2026-11-11:`narengrl@` 实为 `grlge@`)。驱动只点 `member` 行,错地址搜不到人 → 拒发,这是设计行为,不要绕。
- **Slack 收件人按"集合"定,不是按"搜到的第一个"** —— `send --email` 可重复:一个地址 = 该人的 1:1,多个地址 = 恰好这几个人的群。驱动按 Slack 结果行的 `data-type` 过滤(`member` = 人,`mpim` = 多人 DM),并在点开后再核对频道 ID(`D…` 才是单聊),不符就在**输入文字之前**退出。只知道群、不知道 ID 时用 `find --query <名字>` 看候选,再带 `--channel <id>` 发;`--dry-run` 只解析不发送。2026-11-11 给 Janice 的通气就是这么发错的:按地址搜出的第一个结果是含她的群聊,消息进了群。
- **文件沙箱一开，Slack 驱动就起不来。** `workspace-write` 下 Playwright 启动 Chromium 直接失败：`PermissionError: [WinError 5] Access is denied`，栈顶在 `asyncio/windows_events.py::_make_subprocess_transport`（Chromium 的 stdio 管道开不出来）。这不是网络问题也不是登录问题，在沙箱里重试永远不会成功 —— 用放开文件沙箱的桌面会话跑（2026-11-12 已验证：同一条命令在 full-access 下一次通过）。
- **`--headless` 是全局参数，必须写在子命令前面：** `slack_driver.py --headless whoami`；写成 `whoami --headless` 会报 `unrecognized arguments: --headless`。
- **`login` 必须后台跑，前台一定撞超时。** 它要等真人在窗口里登录（邮箱/密码/MFA/passkey，可能几分钟），而前台命令 120 秒就被工具提升为后台任务；正确做法是起后台任务，告诉用户"窗口开了，登完说一声"，再读任务 JSON（`ok: true`），最后跑 `whoami` 独立验证。**别给后台任务加 `--ask`**：那个提问落在 agent 的 stdin 上，用户根本看不见，窗口会被堵在提问这一步（2026-11-12 实际踩到，用户问"我要输入 workspace link 吗"才发现）。
- **提交子仓库时 `-F` 要用绝对路径。** `git -C <repo> commit -F outbox/x.txt` 会以 `<repo>` 为当前目录去解析相对路径，报 `fatal: could not read log file`；先把消息写到绝对路径再传。
- **`teams_web_skill`** —— 网页版 Microsoft 365(Playwright),负责**建会议 + 生成 Teams 链接 + 发邀请**;COM 版做不到带链接,所以发邀请归它。取消/删除/收邀请仍归 `outlook_com_skill`(`cancel-invite` / `delete-appointment` / `respond-meeting`)。
  - 状态目录:`%LOCALAPPDATA%\teams-web-skill\`(profile)`;配置跟代码走,仓库根 `config.json`(gitignore)。
  - **每次新开浏览器都要人工按一次 IBM w3id passkey**,headless 完全过不去(实测停在登录页 exit 3)。所以这个 skill **只能有人在机器前时用**,不是无人值守任务。
  - **时区是账号设置决定的**:账号日历若为印度时区,输入 09:00 会存成 11:30。已在账号设置改为中国时区。若时间出现统一偏移,先查账号日历时区,别改代码。
  - **发送后必须读"已保存的事件"核对**,不能读编辑器——编辑器顶部显示的是输入值,不是落库值。并且**重试前先查 Sent Items**:有一次报 `sent: false` 而邀请其实已经发出。

---

## Python & shell

- Windows 11, Git Bash. Run Python as `py -3 <path/from/repo/root>` **without** `cd`.
- Shell quoting: never put email body text in a shell command string - Bash/PowerShell expand `$60` into `0`. Write the body to a file and pass `--body-file` (see `EMAIL_WORKFLOW.md`).
- **Never capture a CLI's JSON output with PowerShell `>` or a pipe into `py -3 -c`.** `>` under PowerShell 5.1 writes UTF-16LE, so `json.load` dies on `0xff` at byte 0; a pipe re-encodes UTF-8 into the console codepage and mangles Chinese text. Capture in Python instead: `subprocess.run([sys.executable, "<script>", "--json"], capture_output=True, text=True, encoding="utf-8")`. If a file is genuinely needed, use `| Out-File -Encoding utf8`.
- **`curl.exe` cannot do HTTPS inside the sandbox** (Schannel: `SEC_E_NO_CREDENTIALS`; same with `-k` and `Invoke-WebRequest`; plain HTTP works). Python ships its own OpenSSL — use `py -3` + `urllib.request` for reachability probes and page fetches. So the curl proxy fallback above can fail in the sandbox for TLS reasons on top of VPN absence. Known reachable without VPN: redhat.com, api.github.com, docs.python.org, bing.com, baidu.com, api.tavily.com, mcp.tavily.com. Blocked (GFW/DNS-poisoned): wikipedia.org, google.com, duckduckgo.com.

---

## Self-checks before running a command (own repeated mistakes)

Four failures that keep costing round trips are avoidable by checking first, not by retrying differently.

1. **Check the command exists before typing it.** CLI subcommands are not guessable: `list-recent` does not exist in `outlook_skill.py` (it is `find-recent`), and the full list is at the top of `assistant_brain/skills/outlook_com_skill/SKILL.md`. Same for script flags — read `--help` once when unsure, instead of burning a call on `invalid choice`.
2. **Never capture CLI JSON through PowerShell** — `>` writes UTF-16LE and a pipe re-encodes UTF-8; the rule and the `subprocess.run` snippet are under *Python & shell* above.
3. **Edit anchors: `oldString` must not be a prefix of `newString`.** Equal-prefix edits either truncate the tail (the file silently loses text) or get refused as "newString already in the file". Anchor on a *different* line nearby (e.g. the next timeline entry) and put the inserted text in `newString` above it; after any multi-line edit, read the region back.
4. **One read, one write, one verify.** Do not chain exploratory shell calls to discover what a file says and then edit in the same breath — read the exact lines with the read tool first, then make one edit, then validate (`validate_tasks.py`, `pytest`). A failed edit is information: change the anchor, not the wording.

Outlook COM calls (`get-email`, `find-thread`, `find-recent`) each open a session and scan folders — 10-30 s apiece and impossible to make cheap. Budget for them by asking every question a single call must answer, and never call one "just to check" what a task file or snapshot already recorded.

---

## Tooling quirks

- **Custom subagent files** (`.claude/agents/*.md` and the `assistant_brain/agents/` variants) must carry a `name:` frontmatter field matching the intended `subagent_type`, or they silently never register — the session shows only built-in agent types even though workflows reference the custom type. The available-agent-types list loads at session start; a fix needs a new session to take effect. (Found 2026-09-17 when email sync failed to delegate.)
- **DSH global MCP servers** are added as loader patch entries in `~/.dsh/profiles/<profile>/cordis.patch.yml` (top-level YAML array; use an `insert` row with `name: "@deepseek-ai/dsh-mcp-client"` — verify exact package spelling from the installed app — and `config: {serverName, transport, url|command, headers}`). Rows without `insert` are overrides matching an existing `id` and are silently skipped when the id is unknown. `cordis.yml` must not be edited; the home-layer `~/.dsh/cordis.patch.yml` outranks every profile; an empty/comments-only patch file fails boot (use `[]`). Tools surface as `mcp__<serverName>__<tool>`. The running app rewrites `cordis.patch.yml` on GUI settings changes — re-check hand-added entries after touching settings. Never commit API keys; they live only in `~/.dsh`, outside the repo.

---

## Web access

Use Tavily, two steps, in this order:

1. `tavily_search` (1 credit) — find the page using a short unique identifier (`DO188`), not a descriptive phrase.
2. `tavily_extract` (1 credit, advanced depth) — read the page that matched.

Use English keywords for technical topics, and cite source links. `tavily_research` costs ~20 credits — **ask the user first**.

**Network timeout fallback:** when a web tool times out but the information matters, retry once through the IBM intranet proxy:

```bash
curl -x http://proxy.emea.ibm.com:8080 "<url>"
```

IBM intranet/VPN only; verified 2–3s for Wikipedia versus a direct timeout. If the proxy also fails, that usually means the user is off VPN — remind them to connect VPN (or get on the intranet), then retry after they confirm. Do not loop retries in the meantime.
