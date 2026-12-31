"""Daily currency check under launchd, without the Claude app (since 2026-12-28).

launchd (com.stockmodel.currencycheck) starts this Tuesday to Saturday at
06:00 New York, to check the build of the day before: GitHub often starts that
build hours after its 17:00 target, so an evening check gave up too early (it
moved from 17:00 on 2026-12-29). A run started before noon checks yesterday, a
later one checks today; CURRENCY_CHECK_DATE=YYYY-MM-DD names another day. It
runs through Homebrew's Python: on the external LaCie drive macOS grants
removable-volume access per program, and Python has it where /bin/bash does
not. It does what the app task's runbook (SKILL.md) had Claude do:

1. Run mac_run.sh as a child (it polls the site for up to 110 minutes and
   makes the data/snapshots commit itself). If another copy holds the lock,
   wait for it to exit instead of starting a second one.
2. Read ~/CurrencyScreener/status.json and report.md. A status.json not
   written by this run for that day means the check died first: the result is DIED, with the tail
   of the log.
3. Email the report: subject ``Currency check <date>: <RESULT>``, HTML body
   in light and dark mode. The SMTP keys (SMTP_USER, SMTP_APP_PASSWORD, and
   optional SMTP_HOST, SMTP_PORT, EMAIL_TO) are read from the stock model's
   .env, the same account the nightly email uses; CURRENCY_EMAIL_ENV names
   another file. Values already in the environment win.

CURRENCY_DRY=1 prints the email instead of sending it (mac_run.sh still runs
in full). For a test: CURRENCY_CHECK_HOME points at another work folder (as in
mac_run.sh), CURRENCY_CHECK_ARGS passes check_site.py arguments (e.g.
"--wait-min 0"), and CURRENCY_NO_PUSH=1 keeps mac_run.sh from committing. Output goes to ~/Library/Logs/StockModel/currency_launchd.log.
"""
import html
import json
import os
import re
import smtplib
import ssl
import subprocess
import sys
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
W = os.environ.get("CURRENCY_CHECK_HOME") or os.path.expanduser("~/CurrencyScreener")
ENV_FILE = os.environ.get("CURRENCY_EMAIL_ENV") or "/Volumes/LaCie/Projects/Workspace Folder/.env"
DEFAULT_HOST, DEFAULT_PORT = "smtp.mail.me.com", 587
COLORS = {"OK": "#1a7f37", "SKIPPED": "#6e7781", "LATE": "#9a6700"}
RED = "#cf222e"


def log(msg):
    print(f"{datetime.now(NY):%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def check_day(now):
    """The day whose build to check: yesterday before noon, else today."""
    return f"{now - timedelta(days=1) if now.hour < 12 else now:%Y-%m-%d}"


def load_env(path):
    """Export KEY=VALUE lines from *path*; values already set win."""
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.removeprefix("export ").strip()
        os.environ.setdefault(k, v.strip().strip('"').strip("'"))


def outcome(today, status, report, log_tail):
    """(result, report text) for the check of day *today*."""
    if not status or status.get("date") != today:
        got = status.get("date") if status else "none"
        text = (f"# Currency screener check — {today}\n\n"
                f"**Result: DIED** — no new status.json for {today} (the last one is dated {got}): the check "
                f"stopped before writing its report.\n\n## Log tail\n"
                + "".join(f"    {t}\n" for t in log_tail.splitlines()[-30:]))
        return "DIED", text
    return status.get("result", "UNKNOWN"), report


def _inline(s):
    s = html.escape(s)
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)


def render_html(result, text):
    """The report's markdown as a small HTML page that follows light/dark mode."""
    color = COLORS.get(result, RED)
    out, in_list, in_pre = [], False, False
    for line in text.splitlines():
        is_pre = line.startswith("    ")
        is_item = bool(re.match(r"^(- |\d+\. )", line))
        if in_list and not is_item:
            out.append("</ul>")
            in_list = False
        if in_pre and not is_pre:
            out.append("</pre>")
            in_pre = False
        if is_pre:
            if not in_pre:
                out.append("<pre>")
                in_pre = True
            out.append(html.escape(line[4:]))
        elif line.startswith("# "):
            out.append(f"<h2>{_inline(line[2:])}</h2>")
        elif line.startswith("## "):
            out.append(f"<h3>{_inline(line[3:])}</h3>")
        elif is_item:
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{_inline(re.sub(r'^- ', '', line))}</li>")
        elif line.strip():
            out.append(f"<p>{_inline(line)}</p>")
    if in_list:
        out.append("</ul>")
    if in_pre:
        out.append("</pre>")
    style = ("body{font-family:-apple-system,Helvetica,Arial,sans-serif;font-size:14px;"
             "color:#1f2328;background:#ffffff;margin:16px}"
             "h2{font-size:18px;margin:0 0 8px}h3{font-size:15px;margin:16px 0 4px}"
             "ul{margin:4px 0;padding-left:20px}pre{background:#f6f8fa;padding:8px;font-size:12px}"
             ".pill{display:inline-block;color:#fff;border-radius:10px;padding:2px 10px;font-weight:600}"
             "@media (prefers-color-scheme: dark){body{color:#e6edf3;background:#0d1117}"
             "pre{background:#161b22}}")
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="color-scheme" '
            f'content="light dark"><style>{style}</style></head><body>'
            f'<p><span class="pill" style="background:{color}">{html.escape(result)}</span></p>'
            + "\n".join(out) + "</body></html>")


def send(subject, body_html, dry):
    load_env(ENV_FILE)
    user = os.environ.get("SMTP_USER", "")
    to = os.environ.get("EMAIL_TO") or user
    if dry:
        print(f"Subject: {subject}\n\n{body_html}")
        return 0
    if not (user and os.environ.get("SMTP_APP_PASSWORD")):
        log("email: SMTP_USER or SMTP_APP_PASSWORD missing; not sent")
        return 1
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, user, to
    msg.set_content(body_html, subtype="html")
    host = os.environ.get("SMTP_HOST") or DEFAULT_HOST
    port = int(os.environ.get("SMTP_PORT") or DEFAULT_PORT)
    for attempt in (1, 2):
        try:
            ctx = ssl.create_default_context()
            with (smtplib.SMTP_SSL(host, port, timeout=30, context=ctx) if port == 465
                  else smtplib.SMTP(host, port, timeout=30)) as s:
                if port != 465:
                    s.starttls(context=ctx)
                s.login(user, os.environ["SMTP_APP_PASSWORD"])
                s.send_message(msg)
            log(f'email: sent "{subject}"')
            return 0
        except smtplib.SMTPAuthenticationError as e:
            log(f"email: login refused ({e.smtp_code}); not retried")
            return 1
        except (smtplib.SMTPException, OSError) as e:
            log(f"email: attempt {attempt} failed ({e})")
            if attempt == 1:
                time.sleep(30)
    return 1


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _wait_for_lock():
    try:
        pid = int(_read(os.path.join(W, ".check.lock")).strip())
    except ValueError:
        return
    log(f"another check holds the lock (pid {pid}); waiting for it")
    while True:
        try:
            os.kill(pid, 0)
        except OSError:
            return
        time.sleep(60)


def main():
    try:
        return _main()
    except Exception:  # noqa: BLE001 - a crash must still end in an email
        import traceback
        tb = traceback.format_exc()
        print(tb, flush=True)
        today = f"{datetime.now(NY):%Y-%m-%d}"
        text = (f"# Currency screener check — {today}\n\n**Result: DIED** — the launchd launcher "
                f"crashed.\n\n## Traceback\n" + "".join(f"    {t}\n" for t in tb.splitlines()[-30:]))
        send(f"Currency check {today}: DIED", render_html("DIED", text), os.environ.get("CURRENCY_DRY") == "1")
        return 1


def _main():
    dry = os.environ.get("CURRENCY_DRY") == "1"
    now = datetime.now(NY)
    started = time.time()
    day = os.environ.get("CURRENCY_CHECK_DATE") or check_day(now)
    env = dict(os.environ, PATH="/opt/homebrew/bin:" + os.environ.get("PATH", "/usr/bin:/bin"))
    log(f"running mac_run.sh for {day}")
    extra = os.environ.get("CURRENCY_CHECK_ARGS", "").split()
    r = subprocess.run(["/bin/bash", os.path.join(HERE, "mac_run.sh"),
                        "--today", day, *extra], cwd=REPO, env=env,
                       capture_output=True, text=True)
    print((r.stdout or "") + (r.stderr or ""), end="", flush=True)
    log(f"mac_run.sh exited {r.returncode}")
    if "ALREADY RUNNING" in (r.stdout or "") + (r.stderr or ""):
        _wait_for_lock()
    status_file = os.path.join(W, "status.json")
    try:  # one left by an earlier check of the same day does not count
        fresh = os.path.getmtime(status_file) >= started - 1
        status = json.loads(_read(status_file) or "null") if fresh else None
    except (OSError, ValueError):
        status = None
    tail = _read(os.path.join(W, "logs", f"check_{now:%Y-%m-%d}.log")) or (r.stdout or "") + (r.stderr or "")
    result, text = outcome(day, status, _read(os.path.join(W, "report.md")), tail)
    log(f"result: {result}")
    rc = send(f"Currency check {day}: {result}", render_html(result, text), dry)
    return rc if result in ("OK", "SKIPPED", "LATE") else 1


if __name__ == "__main__":
    sys.exit(main())
