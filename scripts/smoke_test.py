#!/usr/bin/env python3
"""Smoke-test a running copy of the app: the whole attendee journey, and (with a staff PIN) check-in too.

    python scripts/smoke_test.py https://your-site.example --email you@your-inbox.com
    STAFF_PIN=123456 python scripts/smoke_test.py https://your-site.example --email you@your-inbox.com

It registers one test attendee. With --email using a real inbox, the ticket email is actually sent there, so
this doubles as the "does the email arrive" test. With STAFF_PIN set it also scans the ticket in, undoes it,
and deletes the test attendee again; without it the attendee stays and you are told how to remove it.
Standard library only, so it runs anywhere Python 3.9+ does. Exit code 0 means everything passed.
"""
import argparse
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

PNG = b"\x89PNG\r\n\x1a\n"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Site:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()), NoRedirect())

    def call(self, method, path, form=None, data=None):
        body, headers = None, {"User-Agent": "smoke-test"}
        if form is not None:
            body = urllib.parse.urlencode(form).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if data is not None:
            body = json.dumps(data).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=body, method=method, headers=headers)
        try:
            with self.opener.open(req, timeout=20) as r:
                return r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:  # 3xx (not followed) and 4xx/5xx arrive here
            return e.code, e.headers, e.read()


failures = []


def check(label, ok, detail=""):
    print(("  ok    " if ok else "  FAIL  ") + label + (f"   ({detail})" if detail and not ok else ""))
    if not ok:
        failures.append(label)
    return ok


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url", help="e.g. https://events.example.com or http://localhost:8000")
    ap.add_argument("--email", help="inbox to send the test ticket to (default: an @example.com address that cannot receive mail)")
    ap.add_argument("--staff-name", default="Smoke Test")
    args = ap.parse_args()
    pin = os.getenv("STAFF_PIN", "")
    stamp = int(time.time())
    email = args.email or f"smoke+{stamp}@example.com"
    s = Site(args.url)

    print(f"\nSmoke test: {s.base}\n\nPublic pages")
    st, h, body = s.call("GET", "/healthz")
    check("health check answers ok", st == 200 and b'"ok"' in body, f"status {st}")
    for path, needle in (("/", b"device"), ("/register", b"consent"), ("/event", b"tablist"),
                         ("/privacy", b"Privacy notice"), ("/resend", b"ticket")):
        st, h, body = s.call("GET", path)
        check(f"GET {path} renders", st == 200 and needle in body, f"status {st}")
    st, h, _ = s.call("GET", "/")
    check("security headers present", bool(h.get("X-Frame-Options")) and "frame-ancestors" in (h.get("Content-Security-Policy") or ""))
    if s.base.startswith("https://"):
        check("site is served over HTTPS (cameras need this)", True)
    else:
        print("  note  not HTTPS: phone cameras will refuse to scan unless this is localhost")

    print("\nRegistration")
    form = {"full_name": "Smoke Test", "email": email, "organization": "Smoke Test Org", "phone": "+1 415 555 0100"}
    st, _, body = s.call("POST", "/register", form={**form})
    check("registering without the privacy box is refused", st == 422, f"status {st}")
    st, h, body = s.call("POST", "/register", form={**form, "consent": "on"})
    loc = h.get("Location", "")
    m = re.search(r"/ticket/(TKT-[0-9A-F]{12})", loc)
    if not check("registration redirects to a ticket page", st == 302 and bool(m), f"status {st}, location {loc!r}"):
        return finish(None, s, pin)
    code = m.group(1)
    st, h, body = s.call("GET", f"/ticket/{code}")
    check("ticket page shows the name and ticket id", st == 200 and b"Smoke Test" in body and code.encode() in body)
    check("ticket page is not cacheable", "no-store" in (h.get("Cache-Control") or ""))
    st, h, png = s.call("GET", f"/ticket/{code}/qr.png")
    check("QR image is a real PNG", st == 200 and png.startswith(PNG) and len(png) > 800, f"{st}, {len(png)} bytes")
    check("QR image is not cacheable", "no-store" in (h.get("Cache-Control") or ""))
    st, _, _ = s.call("POST", "/register", form={**form, "consent": "on"})
    check("registering the same email twice is refused", st in (409, 422), f"status {st}")

    if not pin:
        print("\nStaff checks skipped (set STAFF_PIN to run sign-in, scan, undo and clean-up).")
        return finish(code, s, pin, email)

    print("\nStaff")
    st, _, body = s.call("GET", "/login")
    token = (re.search(rb'name="csrf_token" value="([^"]+)"', body) or [None, b""])[1].decode()
    st, h, _ = s.call("POST", "/login", form={"pin": pin, "name": args.staff_name, "csrf_token": token})
    if not check("staff sign-in works", st == 302, f"status {st} (wrong PIN, or locked out for 15 minutes?)"):
        return finish(code, s, pin, email)
    check("scanner page loads", s.call("GET", "/checkin")[0] == 200)
    check("attendee list loads", s.call("GET", "/admin")[0] == 200)
    st, _, body = s.call("POST", "/api/checkin", data={"code": code})
    check("scanning the ticket checks the attendee in", st == 200 and b'"ok"' in body, f"status {st}")
    st, _, body = s.call("POST", "/api/checkin", data={"code": code})
    check("scanning it again says already checked in", st == 409 and b"duplicate" in body, f"status {st}")
    st, _, body = s.call("POST", "/api/undo", data={"code": code})
    check("undo works", st == 200, f"status {st}")
    st, _, body = s.call("POST", "/api/checkin", data={"code": "TKT-000000000000"})
    check("an unknown ticket is reported as not found", st == 404, f"status {st}")
    st, _, body = s.call("POST", "/api/delete", data={"code": code})
    check("the test attendee is deleted again", st == 200, f"status {st}")
    check("their ticket page is gone", s.call("GET", f"/ticket/{code}")[0] == 404)
    return finish(None, s, pin, email)


def finish(leftover_code, s, pin, email=""):
    print()
    if leftover_code:
        print(f"The test attendee {leftover_code} ({email}) is still registered. Delete it on the Attendees page,")
        print("or rerun with STAFF_PIN set and it will be removed for you.\n")
    if failures:
        print(f"{len(failures)} check(s) FAILED:")
        for f in failures:
            print("  -", f)
        return 1
    print("All checks passed.")
    if email and not email.endswith("@example.com"):
        print(f"Now check the inbox for {email}: the ticket email should be there with the QR code showing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
