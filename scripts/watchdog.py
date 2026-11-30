#!/usr/bin/env python3
"""Email you when the site stops answering, and again when it comes back.

    .venv/bin/python scripts/watchdog.py            # run it in its own Terminal window
    .venv/bin/python scripts/watchdog.py --test     # send one sample alert to check the email works

It checks https://<your site>/healthz every minute from the outside (the same way an attendee reaches it), so
it notices a crashed app, a dropped tunnel, or a script you closed. It sends one email per outage, not one a
minute. Mail goes through the SMTP settings in .env; the alert goes to ALERT_EMAIL, or else PRIVACY_CONTACT.

Limit: it runs on the same computer as the site. If that computer sleeps, loses power or loses internet, the
watchdog stops too and cannot email. For that, also add a free outside monitor (see docs/DEPLOY_LAPTOP.md).
"""
import argparse
import os
import smtplib
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:  # run with the project's .venv python, which has python-dotenv
    pass


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def site_ok(url, timeout=10):
    req = urllib.request.Request(url.rstrip("/") + "/healthz",
                                 headers={"User-Agent": "watchdog", "ngrok-skip-browser-warning": "1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200 and b'"ok"' in r.read()
    except (urllib.error.URLError, OSError, ValueError):
        return False


def send(subject, body, to):
    host = os.getenv("SMTP_HOST", "")
    if not host:
        print(f"{now()}  cannot email: SMTP_HOST is not set in .env")
        return False
    user = os.getenv("SMTP_USER", "")
    msg = EmailMessage()
    msg["Subject"], msg["To"] = subject, to
    msg["From"] = os.getenv("MAIL_FROM") or user
    msg.set_content(body)
    try:
        with smtplib.SMTP(host, int(os.getenv("SMTP_PORT", "587")), timeout=20) as sm:
            sm.starttls()
            if user:
                sm.login(user, os.getenv("SMTP_PASSWORD", ""))
            sm.send_message(msg)
        print(f"{now()}  emailed {to}: {subject}")
        return True
    except Exception as exc:  # no internet is the usual reason; keep watching and try again next time
        print(f"{now()}  could not email ({type(exc).__name__}: {exc})")
        return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=os.getenv("PUBLIC_URL", ""), help="site address (default: PUBLIC_URL from .env)")
    ap.add_argument("--to", default=os.getenv("ALERT_EMAIL") or os.getenv("PRIVACY_CONTACT", ""),
                    help="who to email (default: ALERT_EMAIL, else PRIVACY_CONTACT)")
    ap.add_argument("--interval", type=int, default=60, help="seconds between checks")
    ap.add_argument("--fails", type=int, default=2, help="failed checks in a row before alerting")
    ap.add_argument("--test", action="store_true", help="send one sample alert and exit")
    args = ap.parse_args()
    event = os.getenv("EVENT_NAME", "the event site")
    if not args.url:
        sys.exit("No site address: set PUBLIC_URL in .env or pass --url.")
    if not args.to:
        sys.exit("No one to email: set ALERT_EMAIL (or PRIVACY_CONTACT) in .env or pass --to.")

    if args.test:
        ok = send(f"[test] Watchdog for {event}", "This is a test alert. If you can read it, outage emails will reach you.", args.to)
        sys.exit(0 if ok else 1)

    print(f"{now()}  watching {args.url} every {args.interval}s; alerts go to {args.to}. Ctrl+C to stop.")
    bad, down_since, alerted = 0, None, False
    while True:
        if site_ok(args.url):
            if down_since and alerted:
                send(f"[OK] {event} is back online",
                     f"The site answered again at {now()}.\nIt was down from {down_since}.\n{args.url}", args.to)
            elif down_since:
                print(f"{now()}  back online")
            bad, down_since, alerted = 0, None, False
        else:
            bad += 1
            down_since = down_since or now()
            print(f"{now()}  no answer ({bad} in a row)")
            if bad >= args.fails and not alerted:
                alerted = send(f"[DOWN] {event} is not answering",
                               f"The site stopped answering at {down_since}.\n{args.url}\n\n"
                               "Check that the computer is on, awake and online, then run scripts/start_local.sh "
                               "(and look at its window for errors).", args.to)
        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nstopped")
