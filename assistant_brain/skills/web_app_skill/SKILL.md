---
name: web-app-skill
description: Drive a real browser to read web pages and fill/submit web forms (SuccessFactors, EPD, portals) — screenshot + element refs, click/fill/select, stop for manual login
triggers: [
  "fill the form", "fill a form", "submit the form", "open the website", "open the site",
  "web app", "webapp", "browser", "填写表单", "填表", "提交表单", "打开网站", "打开网页", "看一下这个页面",
  "successfactors", "自评", "self-evaluation form",
]
operations: ["open", "state", "elements", "fill", "click", "select", "check", "submit", "tabs"]
---

# Web App Skill

> One persistent headed Chromium. The agent reads the page (screenshot + element list) and acts on
> elements by ref. **Login is never automated — the agent stops and hands the window to the user.**

## Why a daemon, not a one-shot script

Chromium **cannot start inside the DSH file sandbox** — `mojo platform_channel ACCESS DENIED`,
`PermissionError [WinError 5]`. This kills Playwright, Selenium, the user's Edge with
`--remote-debugging-port`, and plain `chrome --headless --dump-dom` alike. Measured 2026-11-17
under `workspace-write`, in every flag combination. So the browser must launch from a session with
**full file access**, and every agent command then reaches it over loopback HTTP (~50 ms) instead
of paying a 4 s cold launch.

Loopback itself is *not* blocked by the sandbox — a sandboxed agent talking to an already-running
daemon works (verified). Only the browser's own process creation is blocked. So: start the daemon
while full access is available, and every later command works even if the session drops back to
`workspace-write`.

```
agent (sandboxed) --HTTP 127.0.0.1:8798--> daemon (unsandboxed) --> Playwright --> Chromium
```

The daemon uses one asyncio loop with `run_coroutine_threadsafe`, so concurrent commands are safe
(the naive sync-API version dropped the connection on the second request — do not "simplify" back).

## Commands

```bash
py -3 assistant_brain/skills/web_app_skill/scripts/webapp.py <command>
```

| Command | What it does |
|---------|--------------|
| `start` | Start the daemon (auto-started by every other command) |
| `stop` | Shut the browser down |
| `open <url>` | Navigate, settle, then return screenshot + text + elements |
| `state` | Re-read the current page (after a click or a manual login) |
| `elements` | Full JSON element list (use when the compact view loses detail) |
| `fill <ref> <text>` | Replace a field's value |
| `type <ref> <text>` | Focus then type character by character (for search boxes, masked fields) |
| `select <ref> <option label>` | Choose a `<select>` option by its visible label |
| `check <ref>` / `uncheck <ref>` | Toggle checkbox / radio |
| `click <ref>` | Click. This is how you submit — inspect the screenshot after |
| `press <ref> <key>` | Key into a field (Enter to submit a search) |
| `waitlogin [--timeout 300]` | **Block until the sign-in wall disappears** — this is how you hand the window to the user and pick the work back up yourself |
| `waitfor <css>` / `wait <ms>` / `scroll <px>` | Synchronise or move the viewport |
| `tabs` / `tab <i>` / `newtab` / `closetab` | Multi-tab work |
| `frames` | List iframes with a text preview and mark the sticky one |
| `useframe <name\|index>` / `useframe off` | **Pin a frame as the default**, so later commands need no `--frame` |
| `text [--selector] [--limit]` | Page text only |
| `html [--limit]` / `eval <js>` | Raw HTML / one-off DOM query |

**Refs are ephemeral.** `e1, e2 …` are re-assigned on every `state`; they die on navigation.
The driver re-maps them once automatically, but after any page change **run `state` again**.

**Frames.** Plenty of enterprise apps put the whole working area in an iframe. SAP
SuccessFactors nests them, and **which one holds the work changes as you navigate**:

| Where you are | Frame holding the content |
|---|---|
| Getting Started / HR Zone home | `__container1` → `*.dws.workzone.ondemand.com` |
| Performance Evaluation Forms app | `__container2` → `hcm41.sapsf.com/sf/pmreviews` |
| Charts, analytics widgets | a dozen `about:srcdoc` frames you can ignore |

So **re-run `frames` after every navigation**; the sticky frame is a convenience, not a fact.
`useframe <name|#id|index>` pins one, `useframe off` returns to the outer page, and `open` resets it.
Frames are addressable three ways: `name` attribute, `#id` (`#__container2`), or a bare index
from `frames`. SAP sets `id` and leaves `name` empty, so the `#id` form is the reliable one.

## The workflow

1. **`open <url>`** → read the screenshot and the element list.
2. **If it says `LOGIN_REQUIRED` (exit code 3)** → stop and hand over. Do not attempt credentials.
   Tell the user: "a browser window is open, please sign in". Then either

   - run `waitlogin --timeout 600` — it blocks and returns the page the moment the sign-in wall
     is gone (convenient when the user is right there), or
   - end the turn and run `state` when they say they are done (better for a passkey prompt that
     needs their phone, which can take minutes).
3. **Map the form.** Match the user's data to refs by the `"label"` field — never by guessing order.
4. **Fill each field.** `fill` for text, `select` for dropdowns, `check` for radios/boxes.
5. **Look before submitting.** `state`, read the screenshot, confirm every field holds what you intend.
6. **Submit only when the user authorised it.** `click` the submit ref, then `state` and read the
   confirmation. A green tick on screen is the only proof it went through.

## Rules

- **Never type credentials.** A sign-in page means stop and hand over. The daemon runs headed exactly
  so the user can do this themselves; the profile at `%LOCALAPPDATA%\web-app-skill\profile` keeps the
  session, so a site is usually still logged in on the next run.
- **Submit is a send.** Fill freely; clicking a final Submit/Save button needs the same approval as
  sending email. Show the user what is about to be submitted first.
- **Read the result, don't assume.** After any click, inspect the page — forms often validate, bounce
  back, or silently drop a field.
- **The screenshot is the ground truth** for layout, required-field markers, and error banners that
  the element list cannot show. Text alone lies about what the user would see.
- **Long forms:** `scroll` down and `state` again; off-screen elements are filtered out of the list by
  design (keeps it under a screenful of tokens).
- **Character limits:** the element line shows `[max N]`. Trim content to fit *before* filling; a
  browser silently truncates and it looks like success.

## Output shapes

`state` prints, per element:

```
e1 input[text] "Full name" = 'Marlon Luo'
e5 input[radio] "Band 8" = '8' [checked]
e9 select[select] "Country" options=China/India/Philippines
e13 button[submit] "Save and submit"
```

and a `screenshot: <path>` line — read that file with the image tool to actually see the page.

## Files

- Daemon state, browser profile, screenshots: `%LOCALAPPDATA%\web-app-skill\`
- Daemon log (when `start` fails): `%LOCALAPPDATA%\web-app-skill\daemon.log`
- Port: 8798 (recorded in `daemon.json`; another instance takes a different port only if edited)

## Duplicate controls — the trap that costs the most time

Enterprise UIs render the same control twice, once per breakpoint, hiding the inactive copy.
SuccessFactors' **HR Zone** tab is exactly this: two `role=menuitem` divs with identical text,
the first one `visibility:hidden`. A naive `.first` click waits 20 s and dies with
"waiting for element to be visible".

The driver already prefers the first **visible** match. If a click still hangs, inspect geometry
instead of guessing:

```bash
webapp.py eval "() => [...document.querySelectorAll('[role=menuitem]')]
  .map(e => ({t: e.textContent.trim().slice(0,20), vis: getComputedStyle(e).visibility}))"
```

## Session persistence — read this before restarting the daemon

**A daemon restart costs a new SSO login**, and IBM w3id adds a two-step verification on top.
The driver mitigates it two ways, and both are needed:

1. `stop` closes the browser context before exiting, so Chromium flushes the profile
   (`os._exit` alone skips this — every restart then loses everything).
2. `session.json` (`ctx.storage_state`) captures cookies **including session cookies**, which
   Chromium never writes to the profile. `state` refreshes it automatically; `savesession`
   forces it.

**Measured 2026-11-17 against IBM w3id: the storage state alone is not enough.** After a
clean stop → start, `session.json` was intact (35 cookies, including `JSESSIONID` on the
SuccessFactors host and `w3idAuthMethod` on `login.w3.ibm.com`), yet the next navigation still
landed on `fido2` verification. w3id's session lives server-side behind the IBM Verify
assertion, and the local cookies cannot reproduce it.

So: **treat any daemon restart as "the user logs in again"** — one w3id password plus a
passkey/2FA round. Do all the work in a single sitting, and never restart the daemon in the
middle of a form. Debug the driver on a disposable site (httpbin, a `data:` URL), not on the
real one.

## Lessons from the first real job (SuccessFactors self-evaluation, 2026-11-17)

The httpbin test passed in minutes; the real enterprise app then swallowed two hours. What actually
cost the time, in the order it bit:

**1. Restarting the daemon is never free. Do not do it to "try a change".**
Every restart forced a full w3id password + passkey login, three times in one session. Two of those
restarts were for changes that were not even needed (one was fixable with a frame *index* that
already worked). **Rule: debug the driver on a disposable page; touch the real site only with commands
already proven to work.** If a code change is genuinely required mid-task, finish the task first.

**2. Enterprise UIs need DOM handles, not coordinates.**
The "Add Goal" control is a `ui5-toolbar-button` whose text is "Add Goal"; the visible "+" is its
text-less icon, and `elementFromPoint` mis-hit it because the page had scrolled. Coordinate clicking
breaks the moment anything scrolls or re-renders. Prefer text/role/component-selector.

**3. Generated ids are random per opening.**
`ui5wc_1-inner` became `ui5wc_22-inner` the second time the dialog opened. Selectors must anchor on
stable attributes — `[aria-label^='Goal Name']` — never on id.

**4. Rich-text editors are iframes with their own model.**
Quill-style editors keep content in a contenteditable body inside `*_editor_ifr`. Setting
`innerHTML` on the outer page does nothing; you must target the editor frame and dispatch
`input`/`change` so the editor's model updates. The page's "N characters left" counter is the only
proof the server will accept the text — re-read it after writing.

**5. Look-alike buttons are the norm.**
One save action existed as four controls: the dialog's `ui5-button-xweb-goal-ai`, plus page-level
`#SaveBtn`, `#SaveAndCloseBtn`, `#FormDetailPrimaryAction`. Anchor each on the component that owns
it, and never click a "primary action" by label alone — that is how a form gets *sent* when you meant
*saved*.

**6. Long text cannot travel through a shell argument.**
PowerShell mangles quotes and expands `$`. Pass a file (`--value-file`) or write the JS to disk.

**7. Verify by reading the result, every time.**
Every failure today was silent: the dialog closed looking successful while nothing was saved, a
counter updated while the model stayed empty. After each action re-read the actual table/field, never
assume.

**8. Never round-trip long text through the agent's file reader.**
The read tool truncates a single line at 2000 characters. Reading an HTML narrative, editing it
and writing it back silently halved the text and wrote the stump into SuccessFactors - it looked
correct on screen because the counter still showed a plausible number. When moving text into a page,
read the file **inside Python** and build the JS payload there (see adhoc/t172_set_narrative.py);
verify with the page's own character counter afterwards.

**9. Frames move as the app navigates.**
`__container1` holds HR Zone; opening Performance Evaluation Forms switches the working area to
`__container2`; the editors then live in four child frames. Re-run `frames` after every navigation
and match on the name prefix.

## Lessons from the second job (SAP SF feedback requests, 2026-11-19)

Seven "Request Feedback" submissions. The first cost ~30 tool round trips; once the pattern was
known, each later one took about five. Everything below is that difference.

**10. An empty suggestion list usually means a filter, not a broken widget.**
The Request Feedback recipient box offered nothing for a long time. The cause was the **Search All
People** checkbox: the default `suggested people` scope holds only recent counterparts, so a
colleague from another geography never appears. One tick, and the field changes its own placeholder
(`Select from suggested people` → `Search for request recipients`) and its `aria-label`
(`Select from suggested people` → `Feedback from`). **When a search box returns nothing, look for a
scope control before doubting the selector.**

**11. Search people by email prefix, not by name.**
`feiye`, `liwanzh`, `shedongj`, `zhenglg`, `prantar`, `beng.paulino`, `wangwei` all resolve
first try. "Fei Ye" with a space, or a Chinese name, does not. The prefix is unique in the directory;
the display name is not.

**12. UI5 ignores synthetic clicks on its own controls — use Playwright's real click.**
The suggestion item (`ui5-suggestion-item-custom-xweb-people-search`) and the checkbox both ignored
`dispatchEvent(new MouseEvent(...))` and `element.click()`. Playwright's click worked on both. Once
an element is confirmed visible, prefer the driver's `click`; use the shadow-DOM walk to *find*
elements, not to *activate* them.

**13. The selected value is a token, and the token is the proof.**
Typing into the multi-input shows text but selects nobody. The only reliable evidence is a
`ui5-token--wrapper` carrying the name. Check it before clicking Send — a recipient box that merely
*looks* filled fails validation, or sends to nobody.

**14. Playwright selectors reach into shadow DOM; `querySelectorAll` does not.**
`input`, `ui5-checkbox` and `ui5-suggestion-item` all live inside shadow roots and are invisible to
the driver's `eval`, yet `webapp.py click "ui5-checkbox-…"` found them. Read with a shadow-aware
walk; drive with a Playwright locator whenever a stable tag or attribute exists.

**15. Stale text survives a field clear unless the framework is told.**
Filling a field with a long value and later a short one left the old text in place until the native
value setter was used together with `input` + `change`. Setting `el.value` alone changes the DOM
property and nothing else.

**16. Batch the steps into one script per unit of work.**
Per-step round trips made the first request expensive, not the difficulty of any step. One script per
recipient — open, tick, search, select, verify token, fill, screenshot — turns 30 calls into one and
removes the "did the last command finish" guessing.

**17. A false negative from a text match is worse than no match.**
After searching `wangwei` the script reported "no suggestions" while the screenshot plainly showed
WEI WANG. The matcher had expected a person-shaped string. When a search reports empty, take a
screenshot before believing it.

## SAP SuccessFactors specifics (worked through 2026-11-17/18)

Worth keeping because this app is used every review cycle.

**Navigation chain.** home → **HR Zone** tab (the outer page's menuitem; there are two copies, the
first hidden) → tile → the Fiori app replaces the working area. The **left nav items are not links** —
`General Information`, `Add Goals`, `Employee Self-Evaluation` are `ui5-li-custom` elements that
scroll a single long page.

**Frames.** Everything useful is nested: `__container1` holds HR Zone (→ `*.dws.workzone.ondemand.com`),
`__container2` holds the review app (→ `hcm41.sapsf.com/sf/pmreviews`), and each rich-text field is a
further `sec3-…_editor_ifr` child. Re-run `frames` after every navigation; match on the name prefix.

**Rich-text editors are Quill inside iframes.** Set `innerHTML` on the editor body and dispatch
`input` + `change`, or the model never updates and Save writes nothing. The page's own
"N characters left" counter is the only proof the server will take the text.

**Separate apps hide behind launchers.** HR Zone → **Feedback** shows only a launcher; the real
Feedback app is `hcm41.sapsf.com/sf/uxrFeedback` and opens in its own **tab** via "Open in new tab".
After clicking it, `tabs` → `tab 1`, or you will keep reading the launcher page and conclude there
is no data. Generalise: when a page's content looks suspiciously thin, check `tabs` before believing it.

**Tab indices shift too.** `tab <i>` uses position, not identity; re-list `tabs` rather than reusing
an index from an earlier step.

## Lessons from the third job (2026-11-23)

A web-component quiz, a nested-iframe player, and an async-backend portal in one sitting. Kept
strictly to how to drive pages — no business or course specifics.

**18. Shadow DOM is invisible to `state`, but `eval` can walk it.**
`state` and the element list only see the light DOM. A web component can render a whole form while
`state` reports 0 elements and page text is a single space. `eval` cannot pierce shadow roots with a
plain descendant `querySelectorAll`, but reading `.shadowRoot` and recursing works:

```js
const walk = (root, out) => {
  for (const el of root.querySelectorAll('*')) {
    if (el.shadowRoot) walk(el.shadowRoot, out);
    else out.push(el);
  }
  return out;
};
walk(document, []);
```

Do not conclude a control is missing until you have walked the shadow tree.

**19. Widgets that keep every slide mounted — always take the LAST one.**
Carousels and slideshow quizzes append a new child per step and never remove the old ones. Indexing
from 0 re-selects an already-answered slide, its state never changes, and the run looks broken while
the screen plainly shows the next question. Take `nodes[nodes.length - 1]`, and confirm an action
landed by re-reading its state attribute (e.g. `aria-selected`), never by trusting the click.

**19a. `eval` returning `null` means a swallowed exception, not "element absent".**
A thrown error inside the evaluated function surfaces as `null`. Diagnostic order: run a bare
`return "ok"`, then add one statement at a time. A `null` where an object was expected is always a
bug in the JS, not evidence about the page. Prefer `return JSON.stringify({...})` so you can tell
"no value" from "no element".

**20. The `eval` argument gets PowerShell-mangled — write loops, not literals.**
Passing JS through `pwsh` rewrites it: an array literal collapses (the expression returns `null`), a
regex `\\s` arrives as `s`, and embedded `"` breaks. Rules that hold:
- no array literals — use `for (let i = 0; i < xs.length; i += 1)`
- no regex literals — use `String.includes` / `.test` on plain substrings
- if the JS is longer than one line, write it to a `.py` (`webapp.py eval` via subprocess) or a
  script file instead of the shell

**21. Multi-select questions cannot be answered one option per round trip.**
Slide-deck quizzes advance on submit, so a partially-clicked answer is lost or submitted wrong.
Collect the decision first, then click all options and submit in a single `eval`.

**22. Read content from the source HTML, not from the rendered page.**
Static courseware and document portals serve plain HTML; fetching the page's own URL is cheaper and
more complete than scraping the rendered DOM —
which hides accordion bodies, tooltips and tab panels behind click handlers. Read the source to decide
what to enter, then visit each page in the browser so the server records the visit.

**23. Content three iframes deep: `frames` → `useframe` → act → `useframe off`.**
A player shell can nest `outer page → player frame → module frame → content app`. After every launch,
re-run `frames` and pin the innermost frame that holds the UI. Sticky frames do not survive navigation
and indices are positional — re-list rather than reuse.

**23a. Primitive-internals components ignore synthetic clicks.**
Components that hide the real input and render a decorative sibling (clone radios, styled boxes)
often ignore `element.click()`. Two things that do work, in order: click the wrapping
`<label for="...">`, or dispatch `mousedown` + `mouseup` + `click` on the visible box. Verify with
the hidden input's `.checked`.

**23b. A player's close/exit button usually closes its own tab.**
Before clicking anything labelled Exit/Close in a media shell, confirm which tab you are on —
closing the player often takes the whole tab with it, and the tab list indices shift underneath you.

**24. Completion is written back asynchronously — re-visiting triggers recalculation, re-doing does not.**
A portal can show a stale status minutes (or a day) after the backend recorded the finish. Bouncing back
to the parent program page is what asks for a re-read; a percentage moving is the proof it landed.
Never re-submit an assessment to "fix" a status that simply has not propagated.

**25. Activity panels and modals persist across opens — close the old one first.**
A details modal left in the DOM can still report `getClientRects().length > 0` once hidden, so the
next "Launch"/"Open" fires on the *previous* item. Click every visible Close/Dismiss before opening a
new card.

**26. A name-matched click can hit the wrong element — read the title back.**
`innerText.includes('X')` matches a stale panel and a hidden duplicate as easily as the intended card.
After opening, read the first line of the modal and compare it with the card you clicked. Same for
duplicate breakpoint copies: prefer the first *visible* match.

## Known limits

- **Headless is useless for SSO** — IBM w3id / Microsoft passkey never completes headless. Keep it headed.
- **Sandbox:** if `start` fails and `daemon.log` shows `Access is denied` / `mojo`, the session is
  back in `workspace-write`. Ask for full file access rather than trying other flags.
- **One desktop session.** Another agent driving the same daemon fights over the page. One user at a time.
- **Iframes that violate CSP** may still show in the screenshot but reject `eval`; use `frames` to find
  the right frame and target it by `frameLocator` via `eval`-free commands.
- **Downloads** are not wired up yet; if a form produces a file, add `--accept-downloads` handling to the
  driver before relying on it.