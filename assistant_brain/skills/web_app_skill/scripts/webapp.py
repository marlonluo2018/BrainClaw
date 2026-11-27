"""CLI for the web-app skill: drive a real browser to fill and submit web forms.

The browser is a daemon (webapp_driver.py serve). Every command here is one HTTP round trip,
so the agent can look, fill, and click repeatedly without paying a browser launch each time.

Login is never automated: any command that lands on a sign-in page exits with code 3 and
tells the agent to ask the user to finish logging in the visible window.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

STATE_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "web-app-skill")
STATE_FILE = os.path.join(STATE_DIR, "daemon.json")
DRIVER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "webapp_driver.py")
DEFAULT_PORT = 8798

LOGIN_EXIT = 3


def read_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except Exception:
        return None


def base_url():
    st = read_state()
    port = st["port"] if st else DEFAULT_PORT
    return "http://127.0.0.1:%d" % port


def call(cmd, params=None, timeout=120):
    params = params or {}
    data = json.dumps(params).encode()
    req = urllib.request.Request(base_url() + "/" + cmd, data=data,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def alive():
    try:
        return call("ping", timeout=4).get("ok") is True
    except Exception:
        return False


def start_daemon(headless=False):
    os.makedirs(STATE_DIR, exist_ok=True)
    log = os.path.join(STATE_DIR, "daemon.log")
    args = [sys.executable, DRIVER, "serve", "--port", str(DEFAULT_PORT)]
    if headless:
        args.append("--headless")
    creation = 0x00000008
    with open(log, "ab") as fh:
        subprocess.Popen(args, stdout=fh, stderr=fh, creationflags=creation, close_fds=True)
    for _ in range(60):
        time.sleep(1)
        if alive():
            return True
    return False


def ensure_daemon(headless=False):
    if alive():
        return True
    print("(starting browser daemon ...)")
    if start_daemon(headless):
        return True
    print("FAILED to start the browser daemon. Log: " + os.path.join(STATE_DIR, "daemon.log"))
    return False


def fmt_element(el):
    bits = [el["ref"], el.get("tag", "")]
    if el.get("type"):
        bits[1] = "%s[%s]" % (el.get("tag", ""), el["type"])
    line = " ".join(bits)
    if el.get("label"):
        line += ' "' + el["label"] + '"'
    if el.get("value"):
        line += " = " + repr(el["value"])
    if el.get("checked"):
        line += " [checked]"
    if el.get("disabled"):
        line += " [disabled]"
    if el.get("required"):
        line += " [required]"
    if el.get("maxlength"):
        line += " [max %d]" % el["maxlength"]
    if el.get("options"):
        line += " options=" + "/".join(el["options"])
    if el.get("href"):
        line += " -> " + el["href"]
    return line


def emit(res, quiet_text=True):
    if not res.get("ok"):
        print("ERROR " + str(res.get("error")))
        return 1
    if res.get("needs_login"):
        print("LOGIN_REQUIRED")
        print("url: " + str(res.get("url", "")))
        print("screenshot: " + str(res.get("screenshot")))
        print("Log in in the open browser window, then run: webapp.py state")
        return LOGIN_EXIT
    print("url: " + str(res.get("url", "")))
    if res.get("title"):
        print("title: " + str(res.get("title")))
    if res.get("screenshot"):
        print("screenshot: " + res["screenshot"])
    els = res.get("elements")
    if els:
        print("--- %d interactive elements ---" % len(els))
        for el in els:
            print("  " + fmt_element(el))
    if "text" in res and not quiet_text:
        t = res["text"]
        print("--- page text (%d of %d chars) ---" % (len(t), res.get("text_length", len(t))))
        print(t)
    elif "text" in res:
        t = res["text"].strip().replace("\n\n", "\n")
        print("--- page text (%d of %d chars) ---" % (len(t), res.get("text_length", len(t))))
        print(t[:2500])
    return 0


def main():
    ap = argparse.ArgumentParser(description="Drive a browser to fill web forms")
    ap.add_argument("--headless", action="store_true", help="start the browser headless (login impossible)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("start")
    sub.add_parser("stop")
    sub.add_parser("ping")
    sub.add_parser("savesession")
    p = sub.add_parser("state"); p.add_argument("--frame")
    p = sub.add_parser("elements"); p.add_argument("--frame")
    sub.add_parser("tabs")
    sub.add_parser("frames")
    p = sub.add_parser("useframe")
    p.add_argument("frame", nargs="?", default="", help="frame name/url fragment/index, or 'off' to reset")

    p = sub.add_parser("open")
    p.add_argument("url")
    p.add_argument("--settle", type=int, default=1500)
    p = sub.add_parser("text")
    p.add_argument("--selector")
    p.add_argument("--frame")
    p.add_argument("--limit", type=int, default=8000)
    p = sub.add_parser("html")
    p.add_argument("--frame")
    p.add_argument("--limit", type=int, default=20000)
    p = sub.add_parser("eval")
    p.add_argument("js")
    p.add_argument("--frame")
    p = sub.add_parser("evalfile")
    p.add_argument("jsfile")
    p.add_argument("--args", help="path to a JSON file passed as the script's argument")
    p.add_argument("--frame")

    for name in ("fill", "type", "select", "click", "check", "uncheck", "press", "hover"):
        sp = sub.add_parser(name)
        sp.add_argument("target", help="ref from elements (e1, e2 ...) or a CSS selector")
        sp.add_argument("value", nargs="?", default="")
        sp.add_argument("--value-file", help="read the value from this file (long text, quotes, newlines)")
        sp.add_argument("--no-snap", action="store_true")
        sp.add_argument("--frame")
        sp.add_argument("--settle", type=int, default=800, help="ms to wait after acting")

    p = sub.add_parser("tab")
    p.add_argument("i", type=int)
    p = sub.add_parser("newtab")
    p.add_argument("--url")
    sub.add_parser("closetab")
    p = sub.add_parser("wait")
    p.add_argument("ms", type=int, default=1000)
    p = sub.add_parser("waitlogin")
    p.add_argument("--timeout", type=int, default=300)
    p = sub.add_parser("waitfor")
    p.add_argument("selector")
    p.add_argument("--timeout", type=int, default=30)
    p = sub.add_parser("scroll")
    p.add_argument("y", type=int, default=800)

    args = ap.parse_args()

    if args.cmd == "start":
        ok = ensure_daemon(getattr(args, "headless", False))
        print("daemon: " + ("up" if ok else "down"))
        return 0 if ok else 1
    if args.cmd == "stop":
        try:
            call("stop", timeout=5)
        except Exception:
            pass
        try:
            os.remove(STATE_FILE)
        except Exception:
            pass
        print("daemon: stopped")
        return 0
    if args.cmd == "ping":
        print("daemon: " + ("up" if alive() else "down"))
        return 0 if alive() else 1

    if not ensure_daemon(getattr(args, "headless", False)):
        return 1

    try:
        if args.cmd == "savesession":
            r = call("savesession")
            print("session saved: " + str(r.get("saved")) + " -> " + str(r.get("path")))
            return 0 if r.get("saved") else 1
        if args.cmd == "state":
            return emit(call("state", {"frame": args.frame}))
        if args.cmd == "elements":
            res = call("elements", {"frame": args.frame})
            if not res.get("ok"):
                return emit(res)
            if res.get("frame"):
                print("frame: " + str(res["frame"]))
            for el in res.get("elements", []):
                print("  " + fmt_element(el))
            return 0
        if args.cmd == "tabs":
            print(json.dumps(call("tabs"), ensure_ascii=False, indent=1)); return 0
        if args.cmd == "frames":
            r = call("frames")
            for f in r.get("frames", []):
                mark = "*" if f.get("sticky") else " "
                label = f.get("name") or (("#" + f["id"]) if f.get("id") else "(unnamed)")
                print("%s [%d] %-16s %s" % (mark, f["i"], label, f["url"][:80]))
                if f.get("text"):
                    print("      " + f["text"][:100])
            return 0
        if args.cmd == "useframe":
            r = call("useframe", {"frame": args.frame})
            print("frame: " + str(r.get("frame")) + ("  (" + r["url"] + ")" if r.get("url") else ""))
            return 0 if r.get("ok") else 1
        if args.cmd == "open":
            return emit(call("open", {"url": args.url, "settle": args.settle}))
        if args.cmd == "text":
            return emit(call("text", {"selector": args.selector, "frame": args.frame, "limit": args.limit}))
        if args.cmd == "html":
            r = call("html", {"frame": args.frame, "limit": args.limit}); print(r.get("html", "")); return 0
        if args.cmd == "eval":
            r = call("eval", {"js": args.js, "frame": args.frame}); print(json.dumps(r.get("result"), ensure_ascii=False)); return 0
        if args.cmd == "evalfile":
            r = call("evalfile", {"js": args.jsfile, "args": args.args, "frame": args.frame})
            print(json.dumps(r.get("result"), ensure_ascii=False, indent=1))
            return 0 if r.get("ok") else 1
        if args.cmd in ("fill", "type", "select", "click", "check", "uncheck", "press", "hover"):
            target = args.target
            if getattr(args, "value_file", None):
                with open(args.value_file, encoding="utf-8") as fh:
                    args.value = fh.read()
            params = {"value": args.value, "snap": "0" if args.no_snap else "1",
                      "settle": args.settle, "frame": args.frame}
            if target.startswith("e") and target[1:].isdigit():
                params["ref"] = target
            else:
                params["selector"] = target
            return emit(call(args.cmd, params))
        if args.cmd == "tab":
            return emit(call("tab", {"i": args.i}))
        if args.cmd == "newtab":
            return emit(call("newtab", {"url": args.url}))
        if args.cmd == "closetab":
            return emit(call("closetab"))
        if args.cmd == "wait":
            return emit(call("wait", {"ms": args.ms}))
        if args.cmd == "waitlogin":
            r = call("waitlogin", {"timeout": args.timeout}, timeout=args.timeout + 60)
            if r.get("ok") and not r.get("logged_in"):
                print("STILL_ON_LOGIN")
                print("url: " + str(r.get("url")))
                return LOGIN_EXIT
            return emit(r)
        if args.cmd == "waitfor":
            return emit(call("waitfor", {"selector": args.selector, "timeout": args.timeout}))
        if args.cmd == "scroll":
            return emit(call("scroll", {"y": args.y}))
    except urllib.error.URLError as e:
        print("DAEMON_NOT_RUNNING " + str(e)[:200]); return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
