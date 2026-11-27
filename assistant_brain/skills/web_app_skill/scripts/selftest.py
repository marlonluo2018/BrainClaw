"""Self-test for the web-app skill: no network needed beyond httpbin's form page.

Run: py -3 assistant_brain/skills/web_app_skill/scripts/selftest.py
"""
import json
import os
import subprocess
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CLI = os.path.join(HERE, "webapp.py")
PY = sys.executable


def run(*args, expect=None):
    r = subprocess.run([PY, CLI, *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    ok = (expect is None) or (r.returncode == expect)
    print(("PASS " if ok else "FAIL ") + " ".join(args) + "  (exit %d)" % r.returncode)
    if not ok:
        print((r.stdout or "")[:600])
        print((r.stderr or "")[:400])
    return r


def main():
    failures = 0
    if run("start").returncode != 0:
        print("daemon would not start"); return 1
    run("ping", expect=0)

    r = run("open", "https://httpbin.org/forms/post", "--settle", "2000", expect=0)
    if "e1 input[text]" not in r.stdout:
        print("FAIL element refs missing from open output"); failures += 1
    else:
        print("PASS element refs present")

    run("fill", "e1", "Self Test", "--no-snap", expect=0)
    run("fill", "e3", "selftest@example.com", "--no-snap", expect=0)
    run("check", "e5", "--no-snap", expect=0)

    r = run("state", expect=0)
    if "'Self Test'" in r.stdout and "[checked]" in r.stdout:
        print("PASS values persisted in form")
    else:
        print("FAIL values not present in state output"); failures += 1

    r = run("click", "e13", "--settle", "3000", expect=0)
    if '"custname"' in r.stdout or "httpbin.org/post" in r.stdout:
        print("PASS submit reached the POST result page")
    else:
        print("FAIL submit did not navigate"); failures += 1

    # a plain page must not be mistaken for a login wall
    r = run("open", "https://httpbin.org/forms/post", "--settle", "1500", expect=0)
    if "LOGIN_REQUIRED" in r.stdout:
        print("FAIL false-positive login detection"); failures += 1
    else:
        print("PASS no false-positive login detection")

    r = run("state", expect=0)
    shot = ""
    for line in r.stdout.splitlines():
        if line.startswith("screenshot: "):
            shot = line.split(": ", 1)[1].strip()
    if shot and os.path.exists(shot) and os.path.getsize(shot) > 5000:
        print("PASS screenshot written (%d bytes)" % os.path.getsize(shot))
    else:
        print("FAIL screenshot missing or tiny: " + repr(shot)); failures += 1

    run("stop", expect=0)
    print("---")
    print("failures:", failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
