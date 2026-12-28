"""Event registration, QR ticketing and check-in.

Flow:  register form -> SQLite row -> unique QR PNG -> confirmation email -> staff scans QR -> "Checked in".
"""
from __future__ import annotations

import click
import csv
import io
import json
import logging
import os
import re
import secrets
import smtplib
import sqlite3
import threading
import time
from math import ceil
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import make_msgid
from functools import wraps
from pathlib import Path

import qrcode
from dotenv import load_dotenv
from flask import (Flask, Response, abort, g, jsonify, redirect, render_template,
                   request, send_file, session, url_for)
from qrcode.constants import ERROR_CORRECT_M
from itsdangerous import BadSignature, URLSafeTimedSerializer
from werkzeug.middleware.proxy_fix import ProxyFix

load_dotenv()
log = logging.getLogger("events")

# Bump when the privacy notice text changes materially; it is stored with each person's consent.
PRIVACY_VERSION = "2026-11-29"

SCHEMA = """
CREATE TABLE IF NOT EXISTS attendees (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id     TEXT NOT NULL UNIQUE,
    full_name     TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE COLLATE NOCASE,
    organization  TEXT NOT NULL,
    phone         TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    email_status  TEXT NOT NULL DEFAULT 'pending',
    checked_in_at TEXT
);
"""

# Applied in order on startup; the position in this list (+2) is stored in PRAGMA user_version.
MIGRATIONS = [
    """CREATE TABLE IF NOT EXISTS audit (
           id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, action TEXT NOT NULL,
           ticket_id TEXT, actor TEXT, detail TEXT);""",
    # version 3: remember delivery attempts so failed or stuck emails can be retried
    """ALTER TABLE attendees ADD COLUMN email_attempts INTEGER NOT NULL DEFAULT 0;
       ALTER TABLE attendees ADD COLUMN email_attempt_at TEXT;""",
    # version 4: record when and to which privacy notice version each person agreed
    """ALTER TABLE attendees ADD COLUMN consent_at TEXT;
       ALTER TABLE attendees ADD COLUMN consent_version TEXT;""",
]

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
PHONE_RE = re.compile(r"^\+?[0-9][0-9 ()\-.]{5,19}$")


class RateLimiter:
    """Tiny in-memory sliding-window limiter, per process. Good enough for one server;
    use a shared store (or the reverse proxy) if you run several workers.
    Looking a key up never stores anything, and expired keys are swept out regularly, so memory
    stays proportional to recent activity rather than to every visitor ever seen."""

    SWEEP_EVERY = 500

    def __init__(self):
        self.hits: dict[tuple, list[float]] = {}
        self.windows: dict[tuple, float] = {}
        self._adds = 0

    def _live(self, key, window):
        t = time.monotonic()
        return [x for x in self.hits.get(key, []) if t - x < window], t

    def wait_seconds(self, key, limit, window) -> float:
        q, t = self._live(key, window)
        return window - (t - q[0]) if len(q) >= limit else 0

    def add(self, key, window):
        q, t = self._live(key, window)
        q.append(t)
        self.hits[key] = q
        self.windows[key] = window
        self._adds += 1
        if self._adds % self.SWEEP_EVERY == 0:
            self.sweep()

    def take(self, key, limit, window) -> float:
        """Check and count in one go. Returns the wait in seconds, or 0 if the attempt was allowed (and counted)."""
        wait = self.wait_seconds(key, limit, window)
        if not wait:
            self.add(key, window)
        return wait

    def clear(self, key):
        self.hits.pop(key, None)
        self.windows.pop(key, None)

    def sweep(self):
        t = time.monotonic()
        for key in list(self.hits):
            window = self.windows.get(key, 0)
            if not any(t - x < window for x in self.hits[key]):
                self.clear(key)


# Values that look like plain phone numbers cannot contain a formula, so they are exported as-is.
SAFE_NUMBER_RE = re.compile(r"^[+-]?[0-9][0-9 ()\-.]*$")


def csv_safe(v):
    """Neutralise spreadsheet formulas (=, @, or +/- followed by anything but a number)."""
    if isinstance(v, str) and v[:1] in "=+-@\t\r" and v[:1] and not SAFE_NUMBER_RE.match(v):
        return "'" + v
    return v


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean_ts(raw) -> str:
    """Scan time reported by a device that was offline: accept it if it is recent and not in the future."""
    try:
        t = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        t = t.astimezone(timezone.utc)
    except ValueError:
        return now()
    n = datetime.now(timezone.utc)
    if t > n or n - t > timedelta(days=3):
        return now()
    return t.isoformat(timespec="seconds")


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__)
    # Vercel runs the app as short-lived functions: no permanent disk (only /tmp) and no background threads.
    serverless = bool(os.getenv("VERCEL"))
    data_dir = Path(os.getenv("DATA_DIR") or ("/tmp/event-data" if serverless else Path(__file__).parent / "data"))
    vercel_host = (os.getenv("VERCEL_PROJECT_PRODUCTION_URL") if os.getenv("VERCEL_ENV") == "production"
                   else os.getenv("VERCEL_URL"))
    app.config.update(
        DATA_DIR=data_dir,
        DATABASE_URL=os.getenv("DATABASE_URL", ""),              # Postgres; empty = SQLite in DATA_DIR
        CRON_SECRET=os.getenv("CRON_SECRET", ""),                # lets the scheduler call /tasks/retry-emails
        EVENT_NAME=os.getenv("EVENT_NAME", "Event Registration"),
        EVENT_DATE=os.getenv("EVENT_DATE", "Date to be announced"),
        EVENT_LOCATION=os.getenv("EVENT_LOCATION", "Venue to be announced"),
        STAFF_PIN=os.getenv("STAFF_PIN", ""),
        SMTP_HOST=os.getenv("SMTP_HOST", ""),
        SMTP_PORT=int(os.getenv("SMTP_PORT", "587")),
        SMTP_USER=os.getenv("SMTP_USER", ""),
        SMTP_PASSWORD=os.getenv("SMTP_PASSWORD", ""),
        MAIL_FROM=os.getenv("MAIL_FROM", ""),
        PUBLIC_URL=os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL")  # Render sets the latter
        or (f"https://{vercel_host}" if serverless and vercel_host else ""),
        LOGIN_LIMIT=int(os.getenv("LOGIN_LIMIT", "5")),          # wrong PINs per 15 min per IP
        REGISTER_LIMIT=int(os.getenv("REGISTER_LIMIT", "20")),   # registrations per hour per IP
        CAPACITY=int(os.getenv("CAPACITY", "0")),                # 0 = unlimited
        ORGANIZER_NAME=os.getenv("ORGANIZER_NAME", ""),
        PRIVACY_CONTACT=os.getenv("PRIVACY_CONTACT", ""),        # where people send access/deletion requests
        PRIVACY_RETENTION=os.getenv(
            "PRIVACY_RETENTION", "We keep your details only as long as needed to run the event, then delete them."),
        PRIVACY_VERSION=PRIVACY_VERSION,
        SERVERLESS=serverless,
        STAFF_SESSION_HOURS=float(os.getenv("STAFF_SESSION_HOURS", "12")),  # staff must sign in again after this
        PAGE_SIZE=int(os.getenv("PAGE_SIZE", "50")),
        BACKUP_EVERY_HOURS=float(os.getenv("BACKUP_EVERY_HOURS", "24")),    # 0 disables automatic backups
        BACKUP_KEEP=int(os.getenv("BACKUP_KEEP", "14")),
        LOG_LEVEL=os.getenv("LOG_LEVEL", "INFO"),
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_HTTPONLY=True,
        SEND_FILE_MAX_AGE_DEFAULT=31536000,  # static URLs are versioned (see asset())
    )
    if overrides:
        app.config.update(overrides)
    database_url = app.config["DATABASE_URL"]
    if serverless and not database_url:
        raise RuntimeError("DATABASE_URL is not set. Vercel has no permanent disk, so registrations would be lost. "
                           "Connect a Postgres database to the project and redeploy (see docs/DEPLOY_VERCEL.md).")
    trust_proxy = os.getenv("TRUST_PROXY") == "1" or serverless  # Vercel's proxy sets X-Forwarded-* itself
    if trust_proxy:  # behind nginx/Caddy/Render etc.: honour X-Forwarded-* headers
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    if app.config["PUBLIC_URL"].startswith("https://"):
        app.config["SESSION_COOKIE_SECURE"] = True
        if not trust_proxy:
            log.warning("PUBLIC_URL is https but TRUST_PROXY is not set. If this app runs behind a reverse "
                        "proxy, every visitor will look like the same IP to the rate limits. Set TRUST_PROXY=1.")
    app.permanent_session_lifetime = timedelta(hours=app.config["STAFF_SESSION_HOURS"])
    if not logging.getLogger().handlers:  # plain, greppable log lines when run directly or under gunicorn
        logging.basicConfig(level=app.config["LOG_LEVEL"].upper(),
                            format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # Short wordmark engraved on the device: first word of the event name.
    app.config.setdefault("BRAND", (app.config["EVENT_NAME"].split() or ["EVENT"])[0].upper()[:12])
    event_file = Path(os.getenv("EVENT_FILE", Path(__file__).parent / "event.json"))

    data_dir = Path(app.config["DATA_DIR"])
    (data_dir / "qrcodes").mkdir(parents=True, exist_ok=True)
    (data_dir / "outbox").mkdir(parents=True, exist_ok=True)
    app.config["DB_PATH"] = Path(app.config.get("DB_PATH") or data_dir / "event.db")

    # Persistent secret key so sessions survive restarts.
    if not database_url:
        key_file = data_dir / "secret_key"
        if not key_file.exists():
            key_file.write_text(secrets.token_hex(32))
            key_file.chmod(0o600)
        app.secret_key = os.getenv("SECRET_KEY") or key_file.read_text()

    # Staff PIN: use the configured one, otherwise generate one once and keep it in data/staff_pin
    # so every worker process and every restart agrees on it.
    if not app.config["STAFF_PIN"] and not database_url:
        pin_file = data_dir / "staff_pin"
        try:
            fd = os.open(pin_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(f"{secrets.randbelow(10**6):06d}")
            print(f"\n  Generated a staff PIN, saved in {pin_file}. Set STAFF_PIN in .env to choose your own.\n")
        except FileExistsError:
            pass
        for _ in range(50):  # another worker may still be writing it
            pin = pin_file.read_text().strip()
            if pin:
                break
            time.sleep(0.05)
        app.config["STAFF_PIN"] = pin

    if database_url:
        import pgdb

    def connect():
        if database_url:
            return pgdb.Connection(database_url)
        con = sqlite3.connect(app.config["DB_PATH"])
        con.row_factory = sqlite3.Row
        return con

    con = connect()
    if database_url:
        # Every instance shares the session key (and a generated PIN) through the database.
        pgdb.setup(con)
        app.secret_key = os.getenv("SECRET_KEY") or pgdb.shared_value(con, "secret_key", lambda: secrets.token_hex(32))
        if not app.config["STAFF_PIN"]:
            app.config["STAFF_PIN"] = pgdb.shared_value(con, "staff_pin", lambda: f"{secrets.randbelow(10**6):06d}")
            log.warning("STAFF_PIN is not set, so staff sign-in uses a generated PIN kept in the database "
                        "(table meta, key staff_pin). Set STAFF_PIN to choose your own.")
    else:
        con.executescript(SCHEMA)
        version = con.execute("PRAGMA user_version").fetchone()[0]
        for n, sql in enumerate(MIGRATIONS, start=2):
            if version < n:
                con.executescript(sql)
        con.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
        con.commit()
    con.close()

    def db() -> sqlite3.Connection:
        if "db" not in g:
            g.db = connect()
        return g.db

    limiter = pgdb.RateLimiter(db) if database_url else RateLimiter()
    app.limiter = limiter

    @app.teardown_appcontext
    def close_db(_exc):
        con = g.pop("db", None)
        if con is not None:
            con.close()

    # ------------------------------------------------- security: headers, CSRF, assets
    @app.after_request
    def security_headers(resp):
        h = resp.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "same-origin")
        h.setdefault("Content-Security-Policy",
                     "default-src 'self'; img-src 'self' data:; style-src 'self'; style-src-attr 'unsafe-inline'; "
                     "script-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        if request.path.startswith(("/admin", "/api", "/checkin", "/healthz", "/tasks")):
            h["Cache-Control"] = "no-store"
        elif request.path.startswith(("/ticket", "/resend")):
            # A ticket QR works like a password: keep it out of shared and proxy caches.
            h["Cache-Control"] = "private, no-store"
            h.pop("Expires", None)
        return resp

    @app.before_request
    def detect_unconfigured_proxy():
        if not trust_proxy and request.headers.get("X-Forwarded-For") and not app.config.get("PROXY_WARN"):
            app.config["PROXY_WARN"] = True
            log.warning("Saw an X-Forwarded-For header but TRUST_PROXY is not set. All visitors appear to share "
                        "the proxy's IP, so the rate limits apply to everyone at once. Set TRUST_PROXY=1.")

    def csrf_token() -> str:
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(24)
        return session["csrf"]

    def check_csrf():
        sent, expected = request.form.get("csrf_token", ""), session.get("csrf", "")
        if not expected or not secrets.compare_digest(sent, expected):
            abort(400)

    def asset(name: str) -> str:
        """URL for a static file with its modification time, so browsers never serve a stale copy."""
        if serverless:  # deployed files all carry the same fixed date there, so use the deployment instead
            return url_for("static", filename=name, v=os.getenv("VERCEL_DEPLOYMENT_ID", "0")[-12:])
        try:
            v = int((Path(app.static_folder) / name).stat().st_mtime)
        except OSError:
            v = 0
        return url_for("static", filename=name, v=v)

    app.jinja_env.globals.update(csrf_token=csrf_token, asset=asset)

    def audit(action: str, ticket_id: str | None = None, detail: str = "", staff: bool = True):
        if staff:
            actor = f"{session.get('staff_name', 'staff')} @ {request.remote_addr or '?'}"
        else:
            actor = "attendee"
        log.info("audit action=%s ticket=%s actor=%s %s", action, ticket_id or "-", actor, detail)
        with db() as con:
            con.execute("INSERT INTO audit (at, action, ticket_id, actor, detail) VALUES (?,?,?,?,?)",
                        (now(), action, ticket_id, actor, detail))

    # ------------------------------------------------------------------ QR code
    def qr_path(ticket_id: str) -> Path:
        return data_dir / "qrcodes" / f"{ticket_id}.png"

    def make_qr(ticket_id: str) -> Path:
        """Generate (once) a QR PNG whose payload is the unique ticket id."""
        path = qr_path(ticket_id)
        if not path.exists():
            qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, box_size=12, border=3)
            qr.add_data(ticket_id)
            qr.make(fit=True)
            qr.make_image(fill_color="#1d1d1f", back_color="white").save(path)
        return path

    # -------------------------------------------------------------------- email
    def ticket_url(ticket_id: str) -> str:
        """Absolute link for emails. Set PUBLIC_URL so links don't point at localhost."""
        base = app.config["PUBLIC_URL"].rstrip("/")
        if base:
            return base + url_for("ticket", ticket_id=ticket_id)
        return url_for("ticket", ticket_id=ticket_id, _external=True)

    def build_ticket_message(a: sqlite3.Row) -> EmailMessage:
        png = make_qr(a["ticket_id"]).read_bytes()
        cfg = app.config
        sender = cfg["MAIL_FROM"] or cfg["SMTP_USER"] or "tickets@localhost"
        msg = EmailMessage()
        msg["Subject"] = f"Your ticket for {cfg['EVENT_NAME']}"
        msg["From"] = f"{cfg['EVENT_NAME']} <{sender}>"
        msg["To"] = a["email"]
        msg["Message-ID"] = make_msgid(domain="events.local")
        msg.set_content(
            f"Hi {a['full_name']},\n\nYou're registered for {cfg['EVENT_NAME']}.\n"
            f"{cfg['EVENT_DATE']}\n{cfg['EVENT_LOCATION']}\n\n"
            f"Your ticket code: {a['ticket_id']}\n"
            "Show the attached QR code at check-in.\n"
        )
        cid = make_msgid(domain="events.local")
        msg.add_alternative(
            render_template("email.html", a=a, cid=cid[1:-1], cfg=cfg,
                            ticket_url=ticket_url(a["ticket_id"]),
                            privacy_url=(app.config["PUBLIC_URL"].rstrip("/") + url_for("privacy"))
                            if app.config["PUBLIC_URL"] else url_for("privacy", _external=True)),
            subtype="html")
        msg.get_payload()[1].add_related(png, "image", "png", cid=cid)
        msg.add_attachment(png, maintype="image", subtype="png",
                           filename=f"ticket-{a['ticket_id']}.png")
        return msg

    def deliver(msg: EmailMessage, ticket_id: str) -> str:
        """Send (or, with no SMTP configured, save as .eml). Needs no request context."""
        cfg = app.config
        if not cfg["SMTP_HOST"]:
            if serverless:  # nowhere to keep it
                log.warning("SMTP not configured; no email was sent for %s", ticket_id)
                return "saved"
            (data_dir / "outbox" / f"{ticket_id}.eml").write_bytes(bytes(msg))
            log.warning("SMTP not configured; saved email to data/outbox/%s.eml", ticket_id)
            return "saved"
        try:
            with smtplib.SMTP(cfg["SMTP_HOST"], cfg["SMTP_PORT"], timeout=15) as s:
                s.starttls()
                if cfg["SMTP_USER"]:
                    s.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
                s.send_message(msg)
            return "sent"
        except Exception as exc:
            log.exception("Failed to send ticket email for %s", ticket_id)
            app.last_email_error = f"{type(exc).__name__}: {exc}"
            return "failed"

    def set_email_status(ticket_id: str, status: str):
        """Record the outcome of a delivery attempt (also counts it, for the retry worker)."""
        con = connect()
        try:
            with con:
                con.execute(
                    "UPDATE attendees SET email_status=?, email_attempts=email_attempts+1, email_attempt_at=?"
                    " WHERE ticket_id=?", (status, now(), ticket_id))
        finally:
            con.close()

    def send_ticket_email(a: sqlite3.Row) -> str:
        """Email the ticket and record the outcome. With real SMTP this runs in the background
        (returns 'pending') so a slow mail server never holds up the attendee."""
        msg = build_ticket_message(a)
        ticket_id = a["ticket_id"]
        use_thread = app.config.get("EMAIL_ASYNC")
        if use_thread is None:
            use_thread = bool(app.config["SMTP_HOST"]) and not app.config.get("TESTING") and not serverless
        if use_thread:
            with db() as con:
                con.execute("UPDATE attendees SET email_status='pending', email_attempt_at=? WHERE ticket_id=?",
                            (now(), ticket_id))
            threading.Thread(target=lambda: set_email_status(ticket_id, deliver(msg, ticket_id)),
                             daemon=True).start()
            return "pending"
        status = deliver(msg, ticket_id)
        set_email_status(ticket_id, status)
        return status

    MAX_EMAIL_ATTEMPTS = 5

    def retry_pending_emails(now_dt: datetime | None = None, budget: float | None = None) -> int:
        """Re-send tickets whose email failed, or got stuck (e.g. the server restarted mid-send).
        Failed ones back off 2, 4, 8, 16 minutes; stuck ones are picked up after 5 minutes.
        Each row is claimed with a conditional UPDATE, so several workers never double-send.
        `budget` stops starting new sends after that many seconds (the next pass carries on)."""
        started = time.monotonic()
        now_dt = now_dt or datetime.now(timezone.utc)
        con = connect()
        try:
            candidates = con.execute(
                "SELECT ticket_id, email_status, email_attempts, email_attempt_at, created_at FROM attendees"
                " WHERE email_status IN ('pending','sending','failed') AND email_attempts < ?",
                (MAX_EMAIL_ATTEMPTS,)).fetchall()
        finally:
            con.close()
        sent = 0
        for r in candidates:
            if budget is not None and time.monotonic() - started > budget:
                break
            last = datetime.fromisoformat(r["email_attempt_at"] or r["created_at"])
            wait = timedelta(minutes=2 ** r["email_attempts"]) if r["email_status"] == "failed" else timedelta(minutes=5)
            if now_dt - last < wait:
                continue
            con = connect()
            try:
                with con:
                    claimed = con.execute(
                        "UPDATE attendees SET email_status='sending', email_attempt_at=?"
                        " WHERE ticket_id=? AND email_status=? AND COALESCE(email_attempt_at,'')=?",
                        (now_dt.isoformat(timespec="seconds"), r["ticket_id"], r["email_status"],
                         r["email_attempt_at"] or "")).rowcount
                    a = con.execute("SELECT * FROM attendees WHERE ticket_id=?", (r["ticket_id"],)).fetchone()
            finally:
                con.close()
            if not claimed or a is None:
                continue
            with app.test_request_context(base_url=app.config["PUBLIC_URL"] or "http://localhost"):
                msg = build_ticket_message(a)
            set_email_status(r["ticket_id"], deliver(msg, r["ticket_id"]))
            sent += 1
        return sent

    def retry_loop():
        time.sleep(5)
        while True:
            try:
                retry_pending_emails()
            except Exception:
                log.exception("Email retry pass failed")
            time.sleep(60)

    app.retry_pending_emails = retry_pending_emails
    if app.config["SMTP_HOST"] and not app.config.get("TESTING") and app.config.get("EMAIL_RETRY", True) \
            and not serverless:
        threading.Thread(target=retry_loop, daemon=True).start()

    @app.get("/tasks/retry-emails")
    def retry_emails_task():
        """What the retry thread does elsewhere, run by the host's scheduler (vercel.json)."""
        secret = app.config["CRON_SECRET"]
        if not secret or not secrets.compare_digest(
                request.headers.get("Authorization", "").encode(), f"Bearer {secret}".encode()):
            abort(401)
        return jsonify(status="ok", retried=retry_pending_emails(budget=40) if app.config["SMTP_HOST"] else 0)

    # -------------------------------------------------------------------- auth
    def staff_required(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if not session.get("staff"):
                if request.path.startswith("/api/"):
                    return jsonify(status="error", message="Staff sign-in required."), 401
                return redirect(url_for("login", next=request.path))
            return view(*args, **kwargs)
        return wrapper

    # ------------------------------------------------------------ public pages
    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/event")
    def event():
        try:
            extra = json.loads(event_file.read_text())["items"]
        except (OSError, ValueError, KeyError):
            log.exception("Could not read %s", event_file)
            extra = []
        # Date and venue always come from the config; other items appear once they have content.
        items = [
            {"key": "date", "label": "Date", "icon": "calendar", "color": "#F29A2E", "title": app.config["EVENT_DATE"], "rows": []},
            {"key": "venue", "label": "Venue", "icon": "map-pin", "color": "#1D5FE0", "title": app.config["EVENT_LOCATION"], "rows": []},
        ] + [i for i in extra if i.get("rows")]
        return render_template("event.html", items=items)

    def is_full() -> bool:
        cap = app.config["CAPACITY"]
        return bool(cap) and stats()["total"] >= cap

    @app.get("/favicon.ico")
    def favicon():
        return app.send_static_file("favicon.ico")

    @app.get("/privacy")
    def privacy():
        return render_template("privacy.html")

    @app.get("/healthz")
    def healthz():
        """For uptime monitors and hosting platforms. Reveals nothing beyond up/down."""
        try:
            db().execute("SELECT 1").fetchone()
        except sqlite3.Error:
            log.exception("Health check failed")
            return jsonify(status="error"), 503
        return jsonify(status="ok")

    @app.get("/register")
    def register_form():
        errors = {"_form": "Registration is full."} if is_full() else {}
        return render_template("register.html", form={}, errors=errors)

    FORM_FIELDS = ("full_name", "email", "organization", "phone")

    def read_form() -> dict:
        form = {k: (request.form.get(k) or "").strip() for k in FORM_FIELDS}
        form["consent"] = "on" if request.form.get("consent") == "on" else ""
        return form

    def validate_form(form: dict, consent_message: str) -> dict:
        errors: dict[str, str] = {}
        if len(form["full_name"]) < 2:
            errors["full_name"] = "Please enter your full name."
        if not EMAIL_RE.match(form["email"]):
            errors["email"] = "Please enter a valid email address."
        if not form["organization"]:
            errors["organization"] = "Please enter your organization."
        if not PHONE_RE.match(form["phone"]):
            errors["phone"] = "Please enter a valid phone number."
        if not form["consent"]:
            errors["consent"] = consent_message
        for k, limit in (("full_name", 120), ("email", 200), ("organization", 160)):
            if len(form[k]) > limit:
                errors[k] = "That's a little too long."
        return errors

    def insert_attendee(form: dict, *, checked_in: bool = False) -> tuple[str | None, dict]:
        """Create one attendee (optionally already checked in). Returns (ticket_id, errors)."""
        errors: dict[str, str] = {}
        ticket_id = "TKT-" + secrets.token_hex(6).upper()
        cap = app.config["CAPACITY"] or 10**9
        stamp = now()
        try:
            with db() as con:
                # Single statement, so in SQLite the capacity check and the insert cannot race.
                if database_url and app.config["CAPACITY"]:
                    con.lock(pgdb.CAPACITY_LOCK)  # Postgres runs inserts in parallel: take turns
                added = con.execute(
                    "INSERT INTO attendees (ticket_id, full_name, email, organization, phone, created_at,"
                    " consent_at, consent_version, checked_in_at)"
                    " SELECT ?,?,?,?,?,?,?,?,? WHERE (SELECT COUNT(*) FROM attendees) < ?",
                    (ticket_id, form["full_name"], form["email"], form["organization"], form["phone"],
                     stamp, stamp, PRIVACY_VERSION, stamp if checked_in else None, cap)).rowcount
            if not added:
                errors["_form"] = "Registration is full."
        except sqlite3.IntegrityError:
            errors["email"] = "This email is already registered. Check your inbox for your ticket."
        return (None if errors else ticket_id), errors

    @app.post("/register")
    def register():
        form = read_form()
        if request.form.get("website"):  # honeypot
            abort(400)
        errors = validate_form(form, "Please accept the privacy notice to register.")
        ip = request.remote_addr or "?"
        if not errors:
            wait = limiter.wait_seconds(("reg", ip), app.config["REGISTER_LIMIT"], 3600)
            if wait:
                errors["_form"] = f"Too many registrations from this connection. Try again in {ceil(wait / 60)} min."
        ticket_id = None
        if not errors:
            ticket_id, errors = insert_attendee(form)
            if ticket_id:
                limiter.add(("reg", ip), 3600)
        if errors:
            code = 429 if "Too many" in errors.get("_form", "") else 409 if "_form" in errors else 422
            return render_template("register.html", form=form, errors=errors), code

        a = db().execute("SELECT * FROM attendees WHERE ticket_id=?", (ticket_id,)).fetchone()
        audit("register", ticket_id, staff=False)
        send_ticket_email(a)
        return redirect(url_for("ticket", ticket_id=ticket_id))

    @app.route("/walkin", methods=["GET", "POST"])
    @staff_required
    def walkin():
        """Register someone at the door and check them in straight away."""
        form, errors = {}, {}
        if request.method == "POST":
            check_csrf()
            form = read_form()
            errors = validate_form(form, "Confirm the attendee has seen the privacy notice.")
            if not errors:
                ticket_id, errors = insert_attendee(form, checked_in=True)
                if ticket_id:
                    a = db().execute("SELECT * FROM attendees WHERE ticket_id=?", (ticket_id,)).fetchone()
                    audit("walkin", ticket_id)
                    send_ticket_email(a)
                    return redirect(url_for("walkin", done=ticket_id))
            return render_template("walkin.html", form=form, errors=errors, done=None), (409 if "_form" in errors else 422)
        done = None
        if request.args.get("done"):
            done = db().execute("SELECT * FROM attendees WHERE ticket_id=?", (request.args["done"],)).fetchone()
        return render_template("walkin.html", form=form, errors=errors, done=done)

    @app.route("/admin/edit/<ticket_id>", methods=["GET", "POST"])
    @staff_required
    def edit_attendee(ticket_id):
        """Fix a typo in someone's details. If the email changed, the ticket is sent to the new address."""
        a = db().execute("SELECT * FROM attendees WHERE ticket_id=?", (ticket_id,)).fetchone()
        if not a:
            abort(404)
        errors: dict[str, str] = {}
        form = {k: a[k] for k in FORM_FIELDS}
        if request.method == "POST":
            check_csrf()
            form = read_form()
            form["consent"] = "on"  # consent was recorded when they registered; not asked again here
            errors = validate_form(form, "")
            if not errors:
                changed = [k for k in FORM_FIELDS if form[k] != a[k]]
                try:
                    with db() as con:
                        con.execute(
                            "UPDATE attendees SET full_name=?, email=?, organization=?, phone=? WHERE id=?",
                            (form["full_name"], form["email"], form["organization"], form["phone"], a["id"]))
                except sqlite3.IntegrityError:
                    errors["email"] = "Another attendee already uses this email."
                else:
                    if changed:
                        audit("edit", ticket_id, "changed: " + ", ".join(changed))
                    if "email" in changed:
                        with db() as con:
                            con.execute("UPDATE attendees SET email_attempts=0 WHERE id=?", (a["id"],))
                        fresh = db().execute("SELECT * FROM attendees WHERE id=?", (a["id"],)).fetchone()
                        send_ticket_email(fresh)
                    return redirect(url_for("admin", q=ticket_id))
        return render_template("edit.html", a=a, form=form, errors=errors), (422 if errors else 200)

    @app.route("/resend", methods=["GET", "POST"])
    def resend_public():
        """Lets an attendee get their ticket emailed again. The answer never reveals whether the
        address is registered, and the ticket only ever goes to the address on file."""
        sent = False
        if request.method == "POST":
            started = time.monotonic()
            email_addr = (request.form.get("email") or "").strip()
            ip = request.remote_addr or "?"
            if limiter.take(("resend-ip", ip), 5, 3600):
                return render_template("resend.html", sent=False, error="Too many requests. Please try again later."), 429
            worker = None
            if EMAIL_RE.match(email_addr) and not limiter.wait_seconds(("resend-mail", email_addr.lower()), 1, 600):
                a = db().execute("SELECT * FROM attendees WHERE lower(email)=lower(?)", (email_addr,)).fetchone()
                if a:
                    limiter.add(("resend-mail", email_addr.lower()), 600)
                    if serverless:
                        msg = build_ticket_message(a)
                        with db() as con:
                            con.execute("UPDATE attendees SET email_status='pending', email_attempt_at=?"
                                        " WHERE ticket_id=?", (now(), a["ticket_id"]))
                        worker = threading.Thread(daemon=True, target=lambda: set_email_status(
                            a["ticket_id"], deliver(msg, a["ticket_id"])))
                        worker.start()
                    else:
                        send_ticket_email(a)
            if serverless:
                # The function may be frozen once it answers, so give the email time to go out. Everyone waits
                # equally long, or the delay would reveal which addresses are registered. A send that needs
                # longer stays 'pending' and the scheduled retry picks it up.
                time.sleep(max(0, app.config.get("RESEND_WAIT", 5) - (time.monotonic() - started)))
            sent = True
        return render_template("resend.html", sent=sent, error=None)

    @app.get("/ticket/<ticket_id>")
    def ticket(ticket_id):
        a = db().execute("SELECT * FROM attendees WHERE ticket_id=?", (ticket_id,)).fetchone()
        if not a:
            abort(404)
        return render_template("ticket.html", a=a)

    @app.get("/ticket/<ticket_id>/qr.png")
    def ticket_qr(ticket_id):
        if not re.fullmatch(r"TKT-[0-9A-F]{12}", ticket_id):
            abort(404)
        exists = db().execute("SELECT 1 FROM attendees WHERE ticket_id=?", (ticket_id,)).fetchone()
        if not exists:
            abort(404)
        return send_file(make_qr(ticket_id), mimetype="image/png")

    # ------------------------------------------------------------- staff pages
    # A device that has signed in with the right PIN before gets a signed "staff device" cookie.
    # Wrong guesses from unknown devices can lock *them* out, but never a known staff device, so
    # nobody on the venue Wi-Fi can lock the real staff out by guessing PINs. Without the cookie
    # you cannot bypass anything: you still need the PIN, and a known device has its own, wider limit.
    device_cookie = URLSafeTimedSerializer(app.secret_key, salt="staff-device")
    DEVICE_TTL = 30 * 24 * 3600

    def is_known_staff_device() -> bool:
        raw = request.cookies.get("staff_device")
        if not raw:
            return False
        try:
            return device_cookie.loads(raw, max_age=DEVICE_TTL) == "ok"
        except BadSignature:
            return False

    @app.route("/login", methods=["GET", "POST"])
    def login():
        error = None
        if request.method == "POST":
            check_csrf()
            ip = request.remote_addr or "?"
            name = " ".join((request.form.get("name") or "").split())[:40]
            if len(name) < 2:
                return render_template("login.html", error="Enter your name so actions can be traced to you.",
                                       name=name), 422
            known = is_known_staff_device()
            key = ("login-known", ip) if known else ("login", ip)
            limit = app.config["LOGIN_LIMIT"] * (4 if known else 1)
            wait = limiter.take(key, limit, 900)  # counted now, forgotten again if the PIN is right
            if wait:
                return render_template("login.html", error=f"Too many attempts. Try again in {ceil(wait / 60)} min."), 429
            if secrets.compare_digest(request.form.get("pin", ""), app.config["STAFF_PIN"]):
                limiter.clear(key)
                session.clear()  # fresh session on privilege change
                session["staff"] = True
                session["staff_name"] = name
                session.permanent = True  # expires after STAFF_SESSION_HOURS
                nxt = request.args.get("next", "")
                resp = redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("checkin"))
                resp.set_cookie("staff_device", device_cookie.dumps("ok"), max_age=DEVICE_TTL, httponly=True,
                                samesite="Lax", secure=bool(app.config.get("SESSION_COOKIE_SECURE")))
                return resp
            log.warning("wrong staff PIN from %s (name given: %s)", ip, name)
            error = "Incorrect PIN."
        return render_template("login.html", error=error, name=name if request.method == "POST" else ""), \
            (401 if error else 200)

    @app.post("/logout")
    def logout():
        check_csrf()
        session.clear()
        return redirect(url_for("index"))

    @app.get("/checkin")
    @staff_required
    def checkin():
        return render_template("checkin.html", stats=stats())

    def phone_key(phone: str) -> str:
        digits = re.sub(r"\D", "", phone)
        return digits[-9:]  # ignores country code and leading zeros: 0917... == +63 917...

    @app.get("/admin")
    @staff_required
    def admin():
        con = db()
        q = (request.args.get("q") or "").strip()[:80]
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where = ("WHERE full_name LIKE ?1 ESCAPE '\\' OR email LIKE ?1 ESCAPE '\\' OR organization LIKE ?1 ESCAPE '\\'"
                 " OR ticket_id LIKE ?1 ESCAPE '\\' OR phone LIKE ?1 ESCAPE '\\'") if q else ""
        args = (like,) if q else ()
        matched = con.execute(f"SELECT COUNT(*) FROM attendees {where}", args).fetchone()[0]
        size = max(1, app.config["PAGE_SIZE"])
        pages = max(1, ceil(matched / size))
        try:
            page = min(max(1, int(request.args.get("page", 1))), pages)
        except ValueError:
            page = 1
        rows = con.execute(
            f"SELECT * FROM attendees {where} ORDER BY created_at DESC, id DESC LIMIT {size} OFFSET {(page - 1) * size}",
            args).fetchall()
        # Same phone number on more than one registration: probably the same person registering twice.
        seen: dict[str, int] = {}
        for r in con.execute("SELECT phone FROM attendees"):
            k = phone_key(r["phone"])
            if k:
                seen[k] = seen.get(k, 0) + 1
        duplicates = {r["ticket_id"] for r in rows if seen.get(phone_key(r["phone"]), 0) > 1}
        activity = con.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 10").fetchall()
        failed = con.execute("SELECT COUNT(*) FROM attendees WHERE email_status='failed'").fetchone()[0]
        return render_template("admin.html", rows=rows, stats=stats(), activity=activity,
                               capacity=app.config["CAPACITY"], proxy_warning=app.config.get("PROXY_WARN"),
                               privacy_warning=not app.config["PRIVACY_CONTACT"], q=q, page=page, pages=pages,
                               matched=matched, duplicates=duplicates, failed_emails=failed)

    @app.get("/admin/export.csv")
    @staff_required
    def export_csv():
        rows = db().execute("SELECT * FROM attendees ORDER BY id").fetchall()
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["ticket_id", "full_name", "email", "organization", "phone",
                    "registered_at_utc", "email_status", "checked_in_at_utc", "consent_at_utc", "consent_version"])
        for r in rows:
            # Prefix formula-leading characters so spreadsheets don't execute them.
            w.writerow([csv_safe(v) for v in
                        (r["ticket_id"], r["full_name"], r["email"], r["organization"], r["phone"],
                         r["created_at"], r["email_status"], r["checked_in_at"] or "",
                         r["consent_at"] or "", r["consent_version"] or "")])
        return Response(out.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=attendees.csv"})

    def stats() -> dict:
        row = db().execute(
            "SELECT COUNT(*) AS total, COUNT(checked_in_at) AS checked_in FROM attendees").fetchone()
        return {"total": row["total"], "checked_in": row["checked_in"]}

    # --------------------------------------------------------------- JSON API
    def payload_code() -> str:
        data = request.get_json(silent=True) or {}
        return str(data.get("code", "")).strip().upper()

    @app.post("/api/checkin")
    @staff_required
    def api_checkin():
        code = payload_code()
        con = db()
        a = con.execute("SELECT * FROM attendees WHERE ticket_id=?", (code,)).fetchone()
        if not a:
            return jsonify(status="invalid", message="Ticket not found.", **stats()), 404
        data = request.get_json(silent=True) or {}
        offline = "at" in data  # scan was queued on a device that had no connection
        with con:
            changed = con.execute(
                "UPDATE attendees SET checked_in_at=? WHERE id=? AND checked_in_at IS NULL",
                (clean_ts(data["at"]) if offline else now(), a["id"])).rowcount
        if changed:
            audit("checkin", code, "synced from offline queue" if offline else "")
        a = con.execute("SELECT * FROM attendees WHERE id=?", (a["id"],)).fetchone()
        info = dict(name=a["full_name"], organization=a["organization"], ticket_id=a["ticket_id"],
                    checked_in_at=a["checked_in_at"], **stats())
        if changed:
            return jsonify(status="ok", message="Checked in", **info)
        return jsonify(status="duplicate", message="Already checked in", **info), 409

    @app.post("/api/undo")
    @staff_required
    def api_undo():
        code = payload_code()
        with db() as con:
            n = con.execute("UPDATE attendees SET checked_in_at=NULL WHERE ticket_id=?", (code,)).rowcount
        if not n:
            return jsonify(status="invalid", message="Ticket not found."), 404
        audit("undo", code)
        return jsonify(status="ok", message="Check-in undone", **stats())

    @app.post("/api/resend")
    @staff_required
    def api_resend():
        code = payload_code()
        a = db().execute("SELECT * FROM attendees WHERE ticket_id=?", (code,)).fetchone()
        if not a:
            return jsonify(status="invalid", message="Ticket not found."), 404
        if limiter.wait_seconds(("staff-resend", code), 1, 30):
            return jsonify(status="error", message="Already sent a moment ago. Wait 30 seconds."), 429
        limiter.add(("staff-resend", code), 30)
        status = send_ticket_email(a)
        audit("resend", code)
        return jsonify(status="ok", email_status=status)

    @app.post("/api/delete")
    @staff_required
    def api_delete():
        code = payload_code()
        with db() as con:
            n = con.execute("DELETE FROM attendees WHERE ticket_id=?", (code,)).rowcount
        if not n:
            return jsonify(status="invalid", message="Ticket not found."), 404
        for p in (qr_path(code), data_dir / "outbox" / f"{code}.eml"):
            p.unlink(missing_ok=True)
        audit("delete", code)
        return jsonify(status="ok", message="Attendee deleted", **stats())

    def make_backup() -> Path:
        """Consistent copy of the database (safe while the app is running) into data/backups/."""
        if database_url:
            raise click.UsageError("The data is in Postgres: use pg_dump or your database host's backups.")
        bdir = data_dir / "backups"
        bdir.mkdir(exist_ok=True)
        dest = bdir / f"event-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}.db"
        src, dst = connect(), sqlite3.connect(dest)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        dest.chmod(0o600)  # it holds personal data
        for old in sorted(bdir.glob("event-*.db"))[:-max(1, app.config["BACKUP_KEEP"])]:
            old.unlink()
        return dest

    app.make_backup = make_backup

    @app.cli.command("backup")
    def backup_command():
        """Copy the database to data/backups/ and prune old copies (keeps BACKUP_KEEP)."""
        click.echo(f"Backup written to {make_backup()}")

    def backup_loop():
        time.sleep(60)
        every = app.config["BACKUP_EVERY_HOURS"] * 3600
        while True:
            try:
                newest = max((p.stat().st_mtime for p in (data_dir / "backups").glob("event-*.db")), default=0)
                if time.time() - newest >= every:  # restarts and extra workers don't pile up copies
                    log.info("automatic backup: %s", make_backup())
            except Exception:
                log.exception("Automatic backup failed")
            time.sleep(3600)

    if not database_url and app.config["BACKUP_EVERY_HOURS"] > 0 and not app.config.get("TESTING") and app.config.get("AUTO_BACKUP", True):
        threading.Thread(target=backup_loop, daemon=True).start()

    WEAK_PINS = {"123456", "654321", "000000", "111111", "123123", "121212", "112233", "999999"}

    def run_doctor(check_smtp: bool = True) -> list[tuple[str, str]]:
        """Readiness checks for going live. Returns [(level, message)], level is ok / warn / fail."""
        import sys as _sys
        cfg, out = app.config, []

        def add(level, msg):
            out.append((level, msg))

        v = _sys.version_info
        if v >= (3, 10):
            add("ok", f"Python {v.major}.{v.minor}: gets the patched Pillow and python-dotenv")
        else:
            add("warn", f"Python {v.major}.{v.minor}: use 3.10+ in production to get the patched Pillow and python-dotenv")

        pin = os.getenv("STAFF_PIN", "")
        if not pin:
            where = "the database" if database_url else data_dir / "staff_pin"
            add("warn", f"STAFF_PIN is not set: a PIN was generated and is kept in {where}. Choose your own")
        elif pin in WEAK_PINS or len(set(pin)) == 1 or len(pin) < 6:
            add("fail", "STAFF_PIN is easy to guess: use 6+ digits that are not a pattern")
        else:
            add("ok", "STAFF_PIN is set")

        url = cfg["PUBLIC_URL"]
        if not url:
            add("fail", "PUBLIC_URL is not set: links in emails would point at whatever host served the request")
        elif not url.startswith("https://"):
            add("warn", "PUBLIC_URL is not https://: phone cameras will refuse to scan, and logins travel unprotected")
        else:
            add("ok", f"PUBLIC_URL is {url}")
        if url.startswith("https://") and not trust_proxy:
            add("warn", "TRUST_PROXY is not set: if a proxy or host sits in front, every visitor looks like one IP to the rate limits")

        if cfg["EVENT_NAME"] == "Event Registration" or "to be announced" in cfg["EVENT_DATE"] + cfg["EVENT_LOCATION"]:
            add("warn", "EVENT_NAME / EVENT_DATE / EVENT_LOCATION still have their placeholder values")
        else:
            add("ok", f"Event: {cfg['EVENT_NAME']}, {cfg['EVENT_DATE']}, {cfg['EVENT_LOCATION']}")

        if not cfg["PRIVACY_CONTACT"]:
            add("fail", "PRIVACY_CONTACT is not set: attendees are told to contact the organizers but given no address")
        else:
            add("ok", f"Privacy contact: {cfg['PRIVACY_CONTACT']}")
        if not cfg["ORGANIZER_NAME"]:
            add("warn", "ORGANIZER_NAME is not set: the privacy notice says 'The organizers'")

        if not cfg["SMTP_HOST"]:
            add("fail", "SMTP_HOST is not set: tickets are only saved as files in data/outbox, nothing is emailed")
        elif check_smtp:
            try:
                with smtplib.SMTP(cfg["SMTP_HOST"], cfg["SMTP_PORT"], timeout=10) as sm:
                    sm.starttls()
                    if cfg["SMTP_USER"]:
                        sm.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
                add("ok", f"SMTP login to {cfg['SMTP_HOST']}:{cfg['SMTP_PORT']} works. Run `flask --app app test-email you@inbox` to see a real ticket")
            except Exception as exc:
                add("fail", f"SMTP login to {cfg['SMTP_HOST']}:{cfg['SMTP_PORT']} failed: {type(exc).__name__}: {exc}")
        else:
            add("ok", f"SMTP host is {cfg['SMTP_HOST']} (login not tried)")
        if cfg["SMTP_HOST"] and not (cfg["MAIL_FROM"] or cfg["SMTP_USER"]):
            add("warn", "MAIL_FROM is not set")
        if cfg["SMTP_HOST"] == "smtp.gmail.com":
            add("warn", "Gmail allows about 500 emails a day: use a mail service for a bigger event")

        try:
            probe = data_dir / ".write-test"
            probe.write_text("x")
            probe.unlink()
            add("ok", f"Data folder is writable: {data_dir}. " + ("It only holds temporary files; the data is in Postgres"
                if database_url else "Make sure it is on a persistent disk"))
        except OSError as exc:
            add("fail", f"Cannot write to the data folder {data_dir}: {exc}")

        try:
            con = connect()
            total = con.execute("SELECT COUNT(*) FROM attendees").fetchone()[0]
            no_consent = con.execute("SELECT COUNT(*) FROM attendees WHERE consent_at IS NULL").fetchone()[0]
            tests = con.execute("SELECT COUNT(*) FROM attendees WHERE lower(email) LIKE '%@example.%'").fetchone()[0]
            failed = con.execute("SELECT COUNT(*) FROM attendees WHERE email_status='failed'").fetchone()[0]
            version = pgdb.SCHEMA_VERSION if database_url else con.execute("PRAGMA user_version").fetchone()[0]
            con.close()
            add("ok", f"Database opens (schema v{version}), {total} attendee(s)")
            if no_consent:
                add("warn", f"{no_consent} attendee(s) have no consent record (registered before the checkbox existed)")
            if tests:
                add("warn", f"{tests} attendee(s) have @example.* emails and look like test data: clear them before the event")
            if failed:
                add("warn", f"{failed} ticket(s) could not be emailed")
        except sqlite3.Error as exc:
            add("fail", f"Database problem: {exc}")

        if database_url:
            add("warn", "Backups are up to your database host: check how far back it can restore, and export the CSV regularly")
        elif cfg["BACKUP_EVERY_HOURS"] > 0:
            copies = sorted((data_dir / "backups").glob("event-*.db"))
            add("ok" if copies else "warn",
                f"Automatic backups every {cfg['BACKUP_EVERY_HOURS']:g}h"
                + (f", latest {copies[-1].name}" if copies else ", none made yet")
                + ". Copy them off this server too")
        else:
            add("warn", "Automatic backups are off (BACKUP_EVERY_HOURS=0)")
        return out

    app.run_doctor = run_doctor

    @app.cli.command("doctor")
    @click.option("--skip-smtp", is_flag=True, help="Do not try to log in to the mail server.")
    def doctor_command(skip_smtp):
        """Check this installation is ready for a real event. Exits 1 if anything must be fixed."""
        results = run_doctor(check_smtp=not skip_smtp)
        marks = {"ok": "  ok    ", "warn": "  WARN  ", "fail": "  FIX   "}
        for level, msg in results:
            click.echo(marks[level] + msg)
        fixes = sum(1 for lv, _ in results if lv == "fail")
        warns = sum(1 for lv, _ in results if lv == "warn")
        click.echo(f"\n{fixes} to fix, {warns} warning(s).")
        if fixes:
            raise SystemExit(1)

    @app.cli.command("test-email")
    @click.argument("to")
    def test_email_command(to):
        """Send a sample ticket email to TO, to prove delivery and that the QR shows in the message."""
        if not EMAIL_RE.match(to):
            raise click.UsageError("That does not look like an email address.")
        fake = {"ticket_id": "TKT-TEST00000000", "full_name": "Test Attendee", "email": to,
                "organization": "Test", "phone": "-"}
        with app.test_request_context(base_url=app.config["PUBLIC_URL"] or "http://localhost"):
            msg = build_ticket_message(fake)
        app.last_email_error = ""
        status = deliver(msg, fake["ticket_id"])
        qr_path(fake["ticket_id"]).unlink(missing_ok=True)  # the sample ticket is not a real one
        if status == "sent":
            click.echo(f"Sent to {to}. Check the inbox (and the spam folder): the QR code should show in the message "
                       "and the 'View ticket' link should open your real site. The ticket itself is only a sample.")
        elif status == "saved":
            click.echo("SMTP_HOST is not set, so nothing was sent. The message was saved to "
                       f"{data_dir / 'outbox' / (fake['ticket_id'] + '.eml')} instead.")
        else:
            click.echo(f"Could not send: {app.last_email_error}", err=True)
            raise SystemExit(1)

    @app.cli.command("purge")
    @click.option("--days", type=int, required=True,
                  help="Delete attendees who registered more than this many days ago.")
    @click.option("--yes", is_flag=True, help="Actually delete. Without it this only shows what would go.")
    def purge_command(days, yes):
        """Delete old attendee data (rows, QR images, saved emails, audit entries for them)."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
        con = connect()
        ids = [r["ticket_id"] for r in con.execute(
            "SELECT ticket_id FROM attendees WHERE created_at < ?", (cutoff,))]
        click.echo(f"{len(ids)} attendee(s) registered before {cutoff}.")
        if not ids or not yes:
            click.echo("Nothing deleted." if ids else "Nothing to do.")
            if ids:
                click.echo("Dry run: add --yes to delete them.")
            con.close()
            return
        with con:
            con.executemany("DELETE FROM attendees WHERE ticket_id=?", [(i,) for i in ids])
            con.executemany("DELETE FROM audit WHERE ticket_id=?", [(i,) for i in ids])
            con.execute("INSERT INTO audit (at, action, actor, detail) VALUES (?,?,?,?)",
                        (now(), "purge", "cli", f"{len(ids)} attendees older than {days} days"))
        con.close()
        for i in ids:
            for p in (qr_path(i), data_dir / "outbox" / f"{i}.eml"):
                p.unlink(missing_ok=True)
        click.echo(f"Deleted {len(ids)} attendee(s).")

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8000")), debug=os.getenv("FLASK_DEBUG") == "1")
