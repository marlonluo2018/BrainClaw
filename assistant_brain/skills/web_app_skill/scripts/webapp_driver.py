"""web-app skill daemon: one persistent headed Chromium that the agent drives over loopback HTTP.

Why a daemon: Chromium cannot start inside the DSH file sandbox (mojo platform_channel
Access denied), and a cold browser launch per command costs ~4s. So one long-lived browser
runs outside the sandbox and every agent command is a cheap HTTP round trip.

Run:  py -3 webapp_driver.py serve [--port 8798] [--profile <dir>] [--headless]
Stop: py -3 webapp_driver.py stop
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import re
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse  # noqa: F401  (urlparse used by login_signals)

from playwright.async_api import async_playwright

STATE_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "web-app-skill")
PROFILE_DIR = os.path.join(STATE_DIR, "profile")
SHOT_DIR = os.path.join(STATE_DIR, "shots")
STATE_FILE = os.path.join(STATE_DIR, "daemon.json")
# Playwright's storage_state keeps *session* cookies too (expires=-1), which Chromium never
# writes into the profile. IBM w3id hands out session cookies, so without this file every
# daemon restart costs a full SSO + two-step verification.
SESSION_FILE = os.path.join(STATE_DIR, "session.json")

# Hosts and paths that mean "the user has to sign in". Matched against the parsed URL,
# not the raw string, so an app URL that merely mentions "login" in a query string
# (SuccessFactors' own /login/callback redirect_uri) does not read as a login page.
SSO_HOST_SUFFIXES = (
    ".accounts.ondemand.com",
    ".login.microsoftonline.com",
    ".w3id.ibm.com",
    ".okta.com",
    ".auth0.com",
    ".duosecurity.com",
)
# w3id serves its sign-in and its two-step verification from login.w3.ibm.com under
# /authsvc/mtfim/... — that is a login wall even though no password box is on screen
# (the 2FA page only lists the methods, and the agent must not touch them).
SSO_HOST_PREFIXES = ("login.w3.ibm.com", "w3id.ibm.com", "verify.ibm.com", "ibmverify")
SSO_PATH_HINTS = (
    "/login", "/signin", "/sign-in", "/oauth2/authorize", "/saml2", "/adfs", "/sso",
    "/authsvc", "/mtfim", "/mfa", "/2fa", "/verify",
)


def login_signals(url: str, has_password: bool, has_user: bool):
    """Return (needs_login, reason). A password box is decisive; otherwise judge by URL."""
    if has_password:
        return True, "password_field"
    try:
        u = urlparse(url)
    except Exception:
        return False, ""
    host = (u.hostname or "").lower()
    path = (u.path or "").lower()
    for suffix in SSO_HOST_SUFFIXES:
        if host.endswith(suffix) or host == suffix.lstrip("."):
            return True, "sso_host:" + host
    for prefix in SSO_HOST_PREFIXES:
        if host == prefix or host.startswith(prefix + "."):
            return True, "sso_host:" + host
    if any(path.startswith(h) or path.endswith(h) for h in SSO_PATH_HINTS):
        return True, "sso_path:" + path[:60]
    # An email box alone is not a login page: ordinary forms have one (httpbin, EPD briefs).
    # Only a password box or an SSO host/path counts.
    return False, ""


STATE = {}
LOOP = asyncio.new_event_loop()


def run(coro, timeout=90):
    return asyncio.run_coroutine_threadsafe(coro, LOOP).result(timeout)


def save_shot(data: bytes) -> str:
    os.makedirs(SHOT_DIR, exist_ok=True)
    name = "shot-%s.png" % time.strftime("%Y%m%d-%H%M%S")
    path = os.path.join(SHOT_DIR, name)
    with open(path, "wb") as f:
        f.write(data)
    return path


REF_JS = """
() => {
  const sel = 'input, textarea, select, button, a[href], [role=button], [role=link], [role=checkbox], [role=radio], [role=tab], [contenteditable=true]';
  const out = [];
  let i = 0;
  for (const el of document.querySelectorAll(sel)) {
    const r = el.getBoundingClientRect();
    const visible = !!(r.width && r.height) && getComputedStyle(el).visibility !== 'hidden' && getComputedStyle(el).display !== 'none';
    if (!visible) continue;
    if (r.bottom < 0 || r.top > innerHeight * 4) continue;
    const ref = 'e' + (++i);
    el.setAttribute('data-webapp-ref', ref);
    const label = ((el.labels && el.labels.length ? el.labels[0].innerText : '')
                   || el.getAttribute('aria-label')
                   || (el.tagName === 'BUTTON' || el.tagName === 'A' || el.getAttribute('role') ? (el.innerText || '').trim() : '')
                   || el.getAttribute('title')
                   || el.placeholder
                   || el.name
                   || (el.parentElement ? (el.parentElement.innerText || '').trim().slice(0, 60) : '')
                  ).trim();
    out.push({
      ref,
      tag: el.tagName.toLowerCase(),
      type: el.type || el.getAttribute('role') || '',
      label: label.trim().slice(0, 90),
      value: ('value' in el ? String(el.value || '') : el.innerText || '').trim().slice(0, 120),
      checked: !!el.checked,
      disabled: !!el.disabled,
      required: !!el.required,
      maxlength: el.maxLength > 0 ? el.maxLength : null,
      options: el.tagName === 'SELECT' ? [...el.options].map(o => o.text.trim()).slice(0, 20) : null,
      href: el.tagName === 'A' ? el.href.slice(0, 200) : null,
    });
  }
  return out;
}
"""

LOGIN_JS = """
() => {
  const pw = document.querySelector('input[type=password]');
  const user = document.querySelector('input[type=email], input[name*=user], input[name*=email], input[id*=user]');
  return { password: !!pw, user: !!user };
}
"""


async def current_page():
    ctx = STATE["ctx"]
    p = STATE.get("page")
    if p is None or p.is_closed():
        p = ctx.pages[0] if ctx.pages else await ctx.new_page()
        STATE["page"] = p
    return p


FRAME_IDS_JS = """
() => {
  // Playwright's frame.name only reflects the <iframe name=...> attribute. Enterprise shells
  // (SAP Fiori launchpad here) set id="__container1" and leave name empty, so index and url
  // are the only handles — this map lets us translate an id into the frame's position too.
  return [...document.querySelectorAll('iframe')].map((f, i) => ({ i, id: f.id || '', name: f.name || '' }));
}
"""


async def frame_id_map(page):
    try:
        return await page.evaluate(FRAME_IDS_JS)
    except Exception:
        return []


def pick_frame(page, spec, id_map=None):
    """Resolve a frame by name, element id, url fragment, or index. None/'' means the main frame."""
    if spec in (None, "", "main", "0"):
        return page.main_frame
    frames = page.frames
    if str(spec).isdigit():
        i = int(spec)
        return frames[i] if i < len(frames) else page.main_frame
    for f in frames:
        if f.name == spec or spec in f.name:
            return f
    # Match by <iframe id>. Playwright exposes only name/url, but the direct child frames of
    # the main frame come back in document order, which lines up with the iframe list.
    if id_map:
        for pos, entry in enumerate(id_map):
            if entry.get("id") and (entry["id"] == spec or spec in entry["id"]):
                kids = [f for f in frames if f.parent_frame is page.main_frame]
                if pos < len(kids):
                    return kids[pos]
    for f in frames:
        if spec in (f.url or ""):
            return f
    raise RuntimeError("no frame matching %r; frames: %s" % (
        spec, [("%s|%s" % (f.name or "-", f.url[:40])) for f in frames[:12]]))



_ID_MAP_CACHE = {"key": None, "map": []}


def id_map_for(page):
    """Cached iframe-id list for the main frame; refreshed when the url changes."""
    key = page.url
    if _ID_MAP_CACHE["key"] != key:
        _ID_MAP_CACHE["key"] = key
        _ID_MAP_CACHE["map"] = run(frame_id_map(page), timeout=20)
    return _ID_MAP_CACHE["map"]


def resolve_frame(page, spec):
    return pick_frame(page, spec, id_map=id_map_for(page))


def scope(page, q):
    """The evaluate/locator target: the frame the caller named, else the sticky default, else the page."""
    spec = q.get("frame") or STATE.get("frame")
    return resolve_frame(page, spec) if spec else page


async def first_visible(sc, selector):
    """Prefer the visible match.

    Enterprise UIs ship the same control twice — one copy per breakpoint, the inactive one
    hidden. Taking .first blindly waits forever on the hidden copy (SuccessFactors' HR Zone
    tab does exactly this, and Playwright just says "waiting for element to be visible").
    """
    loc = sc.locator(selector)
    try:
        n = await loc.count()
    except Exception:
        return loc.first
    for i in range(min(n, 25)):
        cand = loc.nth(i)
        try:
            if await cand.is_visible():
                return cand
        except Exception:
            continue
    return loc.first


def compact(el):
    out = {"ref": el["ref"], "tag": el["tag"]}
    if el["type"]:
        out["type"] = el["type"]
    if el["label"]:
        out["label"] = el["label"]
    if el["value"]:
        out["value"] = el["value"]
    if el["checked"]:
        out["checked"] = True
    if el["disabled"]:
        out["disabled"] = True
    if el["required"]:
        out["required"] = True
    if el["maxlength"]:
        out["maxlength"] = el["maxlength"]
    if el["options"]:
        out["options"] = el["options"]
    if el["href"]:
        out["href"] = el["href"]
    return out


async def snapshot(page=None, full=True, text_limit=4000, with_elements=True, frame=None):
    p = page or await current_page()
    shot = await p.screenshot(full_page=full)
    path = save_shot(shot)
    sc = pick_frame(p, frame) if frame else p
    try:
        text = await sc.locator("body").inner_text()
    except Exception:
        try:
            text = await p.inner_text("body")
        except Exception:
            text = ""
    login = await p.evaluate(LOGIN_JS)
    url = p.url
    needs_login, reason = login_signals(url, login["password"], login["user"])
    res = {
        "url": url,
        "title": await p.title(),
        "needs_login": needs_login,
        "login_reason": reason,
        "login_hint": {"password_field": login["password"], "user_field": login["user"]},
        "text": text[:text_limit],
        "text_length": len(text),
        "screenshot": path,
        "viewport": p.viewport_size,
    }
    if frame:
        res["frame"] = frame
    if with_elements:
        try:
            els = await sc.evaluate(REF_JS)
            res["elements"] = [compact(e) for e in els]
        except Exception:
            res["elements"] = []
    return res


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(parsed.query, keep_blank_values=True).items()}
        try:
            self._dispatch(parsed.path.strip("/"), q)
        except Exception as e:
            self._json({"ok": False, "error": type(e).__name__ + ": " + str(e)[:400]})

    def do_POST(self):
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            q = json.loads(raw or b"{}")
        except Exception:
            q = {}
        try:
            self._dispatch(parsed.path.strip("/"), q)
        except Exception as e:
            self._json({"ok": False, "error": type(e).__name__ + ": " + str(e)[:400]})

    def _dispatch(self, cmd, q):
        if cmd == "ping":
            return self._json({"ok": True, "pid": os.getpid(), "port": STATE.get("port")})
        if cmd == "stop":
            self._json({"ok": True})
            # Close the context BEFORE exiting: os._exit skips Chromium's shutdown and the
            # profile never flushes its cookies, so every restart would cost a fresh SSO login.
            def shutdown():
                time.sleep(0.3)
                try:
                    run(save_session(), timeout=20)
                except Exception:
                    pass
                try:
                    run(STATE["ctx"].close(), timeout=30)
                except Exception:
                    pass
                try:
                    run(STATE["pw"].stop(), timeout=15)
                except Exception:
                    pass
                time.sleep(0.5)
                os._exit(0)
            threading.Thread(target=shutdown, daemon=True).start()
            return

        if cmd == "open":
            url = q["url"]
            page = run(current_page())
            STATE.pop("frame", None)  # a new page has new frames; stale names would misfire
            run(page.goto(url, wait_until=q.get("wait", "domcontentloaded"), timeout=int(q.get("timeout", 45)) * 1000))
            run(page.wait_for_timeout(int(q.get("settle", 1500))))
            return self._json({"ok": True, **run(snapshot(page))})

        if cmd in ("state", "snap"):
            page = run(current_page())
            res = run(snapshot(page, frame=q.get("frame") or STATE.get("frame"),
                               full=q.get("full", "1") not in ("0", "false")))
            if not res.get("needs_login"):
                run(save_session(), timeout=15)
            return self._json({"ok": True, **res})

        if cmd == "elements":
            page = run(current_page())
            sc = scope(page, q)
            els = run(sc.evaluate(REF_JS))
            return self._json({"ok": True, "url": page.url, "title": run(page.title()),
                               "frame": q.get("frame"), "elements": els})

        if cmd == "text":
            page = run(current_page())
            sc = scope(page, q)
            body = run(sc.locator(q.get("selector") or "body").inner_text())
            return self._json({"ok": True, "text": body[:int(q.get("limit", 8000))], "length": len(body)})

        if cmd == "html":
            page = run(current_page())
            sc = pick_frame(page, q.get("frame")) if q.get("frame") else page
            h = run(sc.content())
            return self._json({"ok": True, "html": h[:int(q.get("limit", 20000))]})

        if cmd == "useframe":
            # Sticky default frame, so every later command stays inside it without repeating
            # --frame. Web apps that keep the form in one iframe (SAP SuccessFactors does)
            # otherwise need the flag on every single command.
            spec = q.get("frame")
            if spec in (None, "", "main", "none", "off"):
                STATE.pop("frame", None)
                return self._json({"ok": True, "frame": None, "note": "back to the main page"})
            page = run(current_page())
            f = resolve_frame(page, spec)
            idmap = run(frame_id_map(page)) or []
            kids = [f2 for f2 in page.frames if f2.parent_frame is page.main_frame]
            label = f.name
            if not label:
                for pos, entry in enumerate(idmap):
                    if pos < len(kids) and kids[pos] is f:
                        label = entry.get("id") or ""
                        break
            STATE["frame"] = label or spec
            return self._json({"ok": True, "frame": STATE["frame"], "url": f.url[:160]})

        if cmd == "frames":
            page = run(current_page())
            idmap = run(frame_id_map(page)) or []
            kids = [f for f in page.frames if f.parent_frame is page.main_frame]
            dom_ids = {}
            for pos, entry in enumerate(idmap):
                if pos < len(kids) and entry.get("id"):
                    dom_ids[id(kids[pos])] = entry["id"]
            out = []
            for i, f in enumerate(page.frames):
                try:
                    txt = run(f.locator("body").inner_text(), timeout=10)[:300]
                except Exception:
                    txt = ""
                frame_id = dom_ids.get(id(f), "")
                out.append({"i": i, "name": f.name, "id": frame_id, "url": f.url[:160],
                            "sticky": bool((f.name or frame_id) and (f.name or frame_id) == STATE.get("frame")),
                            "text": txt.replace("\n", " ")[:200]})
            return self._json({"ok": True, "frames": out})

        if cmd in ("fill", "type", "select", "click", "check", "uncheck", "press", "hover"):
            page = run(current_page())
            ref = q.get("ref")
            target = "[data-webapp-ref='%s']" % ref if ref else q.get("selector")
            if not target:
                return self._json({"ok": False, "error": "need ref or selector"})
            sc = scope(page, q)
            if ref and run(sc.locator(target).count()) == 0:
                # refs are page-specific and die on navigation; re-map them once
                run(sc.evaluate(REF_JS))
                if run(sc.locator(target).count()) == 0:
                    return self._json({"ok": False, "error": "ref %s not on this page any more; run elements again" % ref})
            loc = run(first_visible(sc, target))
            if cmd == "fill":
                run(loc.fill(q.get("value", ""), timeout=20000))
            elif cmd == "type":
                run(loc.click(timeout=20000))
                run(loc.type(q.get("value", ""), delay=int(q.get("delay", 20))))
            elif cmd == "select":
                run(loc.select_option(label=q["value"]))
            elif cmd == "click":
                run(loc.click(timeout=20000))
            elif cmd == "check":
                run(loc.check(timeout=20000))
            elif cmd == "uncheck":
                run(loc.uncheck(timeout=20000))
            elif cmd == "press":
                run(loc.press(q.get("value", "Enter"), timeout=20000))
            elif cmd == "hover":
                run(loc.hover(timeout=20000))
            run(page.wait_for_timeout(int(q.get("settle", 800))))
            if q.get("snap", "1") not in ("0", "false"):
                return self._json({"ok": True, **run(snapshot(page, frame=q.get("frame") or STATE.get("frame")))})
            return self._json({"ok": True, "url": page.url})

        if cmd == "savesession":
            ok = run(save_session(), timeout=20)
            return self._json({"ok": True, "saved": ok, "path": SESSION_FILE})

        if cmd == "waitlogin":
            # Block until the sign-in wall is gone (the user finished logging in) or the
            # timeout expires. Polls the same signals the snapshot uses.
            page = run(current_page())
            deadline = time.time() + float(q.get("timeout", 300))
            while time.time() < deadline:
                sig = run(page.evaluate(LOGIN_JS))
                needs, reason = login_signals(page.url, sig["password"], sig["user"])
                if not needs:
                    run(page.wait_for_timeout(1200))
                    run(save_session(), timeout=20)
                    return self._json({"ok": True, "logged_in": True, **run(snapshot(page))})
                run(page.wait_for_timeout(int(q.get("interval", 3000))))
            return self._json({"ok": True, "logged_in": False, "url": page.url,
                               "note": "still on the sign-in page after %ss" % q.get("timeout", 300)})

        if cmd == "waitfor":
            page = run(current_page())
            run(page.wait_for_selector(q.get("selector"), timeout=int(q.get("timeout", 30)) * 1000))
            return self._json({"ok": True, **run(snapshot(page))})

        if cmd == "wait":
            page = run(current_page())
            run(page.wait_for_timeout(int(q.get("ms", 1000))))
            return self._json({"ok": True, **run(snapshot(page))})

        if cmd == "scroll":
            page = run(current_page())
            run(page.mouse.wheel(0, int(q.get("y", 800))))
            run(page.wait_for_timeout(600))
            return self._json({"ok": True, **run(snapshot(page))})

        if cmd == "eval":
            page = run(current_page())
            sc = scope(page, q)
            return self._json({"ok": True, "result": run(sc.evaluate(q["js"]))})

        if cmd == "evalfile":
            # Long text (a paragraph of review narrative) cannot survive a shell argument:
            # PowerShell mangles quotes and newlines, and dollar signs expand. Read both the
            # script and its arguments from disk instead.
            page = run(current_page())
            sc = scope(page, q)
            with open(q["js"], encoding="utf-8") as f:
                js = f.read()
            payload = None
            if q.get("args"):
                with open(q["args"], encoding="utf-8") as f:
                    payload = json.load(f)
            return self._json({"ok": True, "result": run(sc.evaluate(js, payload))})

        if cmd == "tabs":
            ctx = STATE["ctx"]
            return self._json({"ok": True, "tabs": [{"i": i, "url": p.url, "title": p.title() and ""} for i, p in enumerate(ctx.pages)], "current": ctx.pages.index(STATE["page"]) if STATE.get("page") in ctx.pages else 0})

        if cmd == "tab":
            ctx = STATE["ctx"]
            i = int(q.get("i", 0))
            if i < len(ctx.pages):
                STATE["page"] = ctx.pages[i]
                return self._json({"ok": True, **run(snapshot(STATE["page"]))})
            return self._json({"ok": False, "error": "no such tab"})

        if cmd == "newtab":
            page = run(STATE["ctx"].new_page())
            STATE["page"] = page
            if q.get("url"):
                run(page.goto(q["url"], wait_until="domcontentloaded", timeout=45000))
            return self._json({"ok": True, **run(snapshot(page))})

        if cmd == "closetab":
            ctx = STATE["ctx"]
            page = run(current_page())
            run(page.close())
            p = ctx.pages[0] if ctx.pages else run(ctx.new_page())
            STATE["page"] = p
            return self._json({"ok": True, **run(snapshot(p))})

        return self._json({"ok": False, "error": "unknown command: " + cmd}, 404)


async def save_session():
    """Snapshot cookies + localStorage so a restart does not force a new SSO login."""
    try:
        await STATE["ctx"].storage_state(path=SESSION_FILE)
        return True
    except Exception:
        return False


async def boot(headless: bool, profile: str):
    pw = await async_playwright().start()
    os.makedirs(profile, exist_ok=True)
    kwargs = dict(
        user_data_dir=profile,
        headless=headless,
        viewport={"width": 1440, "height": 900},
        args=["--disable-blink-features=AutomationControlled"],
    )
    if os.path.exists(SESSION_FILE):
        kwargs["storage_state"] = SESSION_FILE
    try:
        ctx = await pw.chromium.launch_persistent_context(**kwargs)
    except Exception:
        # A stale or incompatible session file must never block startup
        kwargs.pop("storage_state", None)
        ctx = await pw.chromium.launch_persistent_context(**kwargs)
    page = ctx.pages[0] if ctx.pages else await ctx.new_page()
    STATE.update({"pw": pw, "ctx": ctx, "page": page, "ok": True})


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=8798)
    s.add_argument("--profile", default=PROFILE_DIR)
    s.add_argument("--headless", action="store_true")
    sub.add_parser("stop")
    args = ap.parse_args()

    if args.cmd == "stop":
        try:
            with open(STATE_FILE) as f:
                info = json.load(f)
            import urllib.request
            urllib.request.urlopen("http://127.0.0.1:%d/stop" % info["port"], timeout=5)
            print("stopped")
        except Exception as e:
            print("nothing to stop:", type(e).__name__)
        return

    os.makedirs(STATE_DIR, exist_ok=True)
    threading.Thread(target=LOOP.run_forever, daemon=True).start()
    time.sleep(0.4)
    run(boot(args.headless, args.profile), timeout=120)
    STATE["port"] = args.port

    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with open(STATE_FILE, "w") as f:
        json.dump({"port": args.port, "pid": os.getpid(), "started": time.time()}, f)
    print("READY port=%d pid=%d profile=%s" % (args.port, os.getpid(), args.profile), flush=True)

    def graceful(*_a):
        try:
            run(save_session(), timeout=20)
        except Exception:
            pass
        try:
            run(STATE["ctx"].close(), timeout=30)
        except Exception:
            pass
        try:
            run(STATE["pw"].stop(), timeout=15)
        except Exception:
            pass
        os._exit(0)

    try:
        signal.signal(signal.SIGINT, graceful)
        signal.signal(signal.SIGTERM, graceful)
    except Exception:
        pass

    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
