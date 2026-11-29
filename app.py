"""Event registration, QR ticketing and check-in.

Flow:  register form -> SQLite row -> unique QR PNG -> confirmation email -> staff scans QR -> "Checked in".
"""
from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
import secrets
import smtplib
import sqlite3
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import make_msgid
from functools import wraps
from pathlib import Path

import qrcode
from dotenv import load_dotenv
from flask import (Flask, Response, abort, g, jsonify, redirect, render_template,
                   request, send_file, session, url_for)
from qrcode.constants import ERROR_CORRECT_M

load_dotenv()
log = logging.getLogger("events")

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

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
PHONE_RE = re.compile(r"^\+?[0-9][0-9 ()\-.]{5,19}$")


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_app(overrides: dict | None = None) -> Flask:
    app = Flask(__name__)
    data_dir = Path(os.getenv("DATA_DIR", Path(__file__).parent / "data"))
    app.config.update(
        DATA_DIR=data_dir,
        EVENT_NAME=os.getenv("EVENT_NAME", "Event Registration"),
        EVENT_DATE=os.getenv("EVENT_DATE", "Date to be announced"),
        EVENT_LOCATION=os.getenv("EVENT_LOCATION", "Venue to be announced"),
        STAFF_PIN=os.getenv("STAFF_PIN", ""),
        SMTP_HOST=os.getenv("SMTP_HOST", ""),
        SMTP_PORT=int(os.getenv("SMTP_PORT", "587")),
        SMTP_USER=os.getenv("SMTP_USER", ""),
        SMTP_PASSWORD=os.getenv("SMTP_PASSWORD", ""),
        MAIL_FROM=os.getenv("MAIL_FROM", ""),
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_HTTPONLY=True,
    )
    if overrides:
        app.config.update(overrides)
    # Short wordmark engraved on the device: first word of the event name.
    app.config.setdefault("BRAND", (app.config["EVENT_NAME"].split() or ["EVENT"])[0].upper()[:12])
    event_file = Path(os.getenv("EVENT_FILE", Path(__file__).parent / "event.json"))

    data_dir = Path(app.config["DATA_DIR"])
    (data_dir / "qrcodes").mkdir(parents=True, exist_ok=True)
    (data_dir / "outbox").mkdir(parents=True, exist_ok=True)
    app.config["DB_PATH"] = Path(app.config.get("DB_PATH") or data_dir / "event.db")

    # Persistent secret key so sessions survive restarts.
    key_file = data_dir / "secret_key"
    if not key_file.exists():
        key_file.write_text(secrets.token_hex(32))
        key_file.chmod(0o600)
    app.secret_key = os.getenv("SECRET_KEY") or key_file.read_text()

    # Staff PIN: use the configured one, or generate one and print it once at startup.
    if not app.config["STAFF_PIN"]:
        app.config["STAFF_PIN"] = f"{secrets.randbelow(10**6):06d}"
        print(f"\n  Staff PIN (set STAFF_PIN in .env to fix it): {app.config['STAFF_PIN']}\n")

    def connect() -> sqlite3.Connection:
        con = sqlite3.connect(app.config["DB_PATH"])
        con.row_factory = sqlite3.Row
        return con

    with connect() as con:
        con.executescript(SCHEMA)

    def db() -> sqlite3.Connection:
        if "db" not in g:
            g.db = connect()
        return g.db

    @app.teardown_appcontext
    def close_db(_exc):
        con = g.pop("db", None)
        if con is not None:
            con.close()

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
    def send_ticket_email(a: sqlite3.Row) -> str:
        """Email the ticket. Returns 'sent', 'saved' (no SMTP configured -> .eml in outbox) or 'failed'."""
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
                            ticket_url=url_for("ticket", ticket_id=a["ticket_id"], _external=True)),
            subtype="html")
        msg.get_payload()[1].add_related(png, "image", "png", cid=cid)
        msg.add_attachment(png, maintype="image", subtype="png",
                           filename=f"ticket-{a['ticket_id']}.png")

        if not cfg["SMTP_HOST"]:
            (data_dir / "outbox" / f"{a['ticket_id']}.eml").write_bytes(bytes(msg))
            log.warning("SMTP not configured; saved email to data/outbox/%s.eml", a["ticket_id"])
            return "saved"
        try:
            with smtplib.SMTP(cfg["SMTP_HOST"], cfg["SMTP_PORT"], timeout=15) as s:
                s.starttls()
                if cfg["SMTP_USER"]:
                    s.login(cfg["SMTP_USER"], cfg["SMTP_PASSWORD"])
                s.send_message(msg)
            return "sent"
        except Exception:
            log.exception("Failed to send ticket email to %s", a["email"])
            return "failed"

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

    @app.get("/register")
    def register_form():
        return render_template("register.html", form={}, errors={})

    @app.post("/register")
    def register():
        form = {k: (request.form.get(k) or "").strip()
                for k in ("full_name", "email", "organization", "phone")}
        errors: dict[str, str] = {}
        if request.form.get("website"):  # honeypot
            abort(400)
        if len(form["full_name"]) < 2:
            errors["full_name"] = "Please enter your full name."
        if not EMAIL_RE.match(form["email"]):
            errors["email"] = "Please enter a valid email address."
        if not form["organization"]:
            errors["organization"] = "Please enter your organization."
        if not PHONE_RE.match(form["phone"]):
            errors["phone"] = "Please enter a valid phone number."
        for k, limit in (("full_name", 120), ("email", 200), ("organization", 160)):
            if len(form[k]) > limit:
                errors[k] = "That's a little too long."

        if not errors:
            ticket_id = "TKT-" + secrets.token_hex(6).upper()
            try:
                with db() as con:
                    con.execute(
                        "INSERT INTO attendees (ticket_id, full_name, email, organization, phone, created_at)"
                        " VALUES (?,?,?,?,?,?)",
                        (ticket_id, form["full_name"], form["email"], form["organization"],
                         form["phone"], now()))
            except sqlite3.IntegrityError:
                errors["email"] = "This email is already registered. Check your inbox for your ticket."
        if errors:
            return render_template("register.html", form=form, errors=errors), 422

        a = db().execute("SELECT * FROM attendees WHERE ticket_id=?", (ticket_id,)).fetchone()
        make_qr(ticket_id)
        status = send_ticket_email(a)
        with db() as con:
            con.execute("UPDATE attendees SET email_status=? WHERE id=?", (status, a["id"]))
        return redirect(url_for("ticket", ticket_id=ticket_id))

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
    @app.route("/login", methods=["GET", "POST"])
    def login():
        error = None
        if request.method == "POST":
            if secrets.compare_digest(request.form.get("pin", ""), app.config["STAFF_PIN"]):
                session["staff"] = True
                nxt = request.args.get("next", "")
                return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("checkin"))
            error = "Incorrect PIN."
        return render_template("login.html", error=error), (401 if error else 200)

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("index"))

    @app.get("/checkin")
    @staff_required
    def checkin():
        return render_template("checkin.html", stats=stats())

    @app.get("/admin")
    @staff_required
    def admin():
        rows = db().execute("SELECT * FROM attendees ORDER BY created_at DESC, id DESC").fetchall()
        return render_template("admin.html", rows=rows, stats=stats())

    @app.get("/admin/export.csv")
    @staff_required
    def export_csv():
        rows = db().execute("SELECT * FROM attendees ORDER BY id").fetchall()
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["ticket_id", "full_name", "email", "organization", "phone",
                    "registered_at", "email_status", "checked_in_at"])
        for r in rows:
            # Prefix formula-leading characters so spreadsheets don't execute them.
            w.writerow([("'" + v if isinstance(v, str) and v[:1] in "=+-@" else v) for v in
                        (r["ticket_id"], r["full_name"], r["email"], r["organization"], r["phone"],
                         r["created_at"], r["email_status"], r["checked_in_at"] or "")])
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
        with con:
            changed = con.execute(
                "UPDATE attendees SET checked_in_at=? WHERE id=? AND checked_in_at IS NULL",
                (now(), a["id"])).rowcount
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
        return jsonify(status="ok", message="Check-in undone", **stats())

    @app.post("/api/resend")
    @staff_required
    def api_resend():
        code = payload_code()
        a = db().execute("SELECT * FROM attendees WHERE ticket_id=?", (code,)).fetchone()
        if not a:
            return jsonify(status="invalid", message="Ticket not found."), 404
        status = send_ticket_email(a)
        with db() as con:
            con.execute("UPDATE attendees SET email_status=? WHERE id=?", (status, a["id"]))
        return jsonify(status="ok", email_status=status)

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=os.getenv("FLASK_DEBUG") == "1")
