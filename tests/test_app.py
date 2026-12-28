import email
import re
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from email import policy

import pytest

from app import create_app

FIELDS = {"full_name": "Jane Appleseed", "email": "jane@example.com",
          "organization": "Acme Inc.", "phone": "+1 415 555 0123"}
GOOD = {**FIELDS, "consent": "on"}  # what the form posts when the privacy box is ticked


@pytest.fixture
def app(tmp_path):
    return create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "123456", "TESTING": True})


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def staff(app):
    c = app.test_client()
    login(c)
    return c


def login(client, pin="123456"):
    html = client.get("/login").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    return client.post("/login", data={"pin": pin, "name": "Test Staff", "csrf_token": token})


def register(client, **over):
    return client.post("/register", data={**GOOD, **over})


def rows(app):
    con = sqlite3.connect(app.config["DB_PATH"])
    con.row_factory = sqlite3.Row
    return con.execute("SELECT * FROM attendees").fetchall()


# 1. Registration captures all fields -------------------------------------------------
def test_registration_stores_every_field(app, client):
    r = register(client)
    assert r.status_code == 302 and "/ticket/TKT-" in r.headers["Location"]
    (row,) = rows(app)
    assert (row["full_name"], row["email"], row["organization"], row["phone"]) == tuple(FIELDS.values())
    assert row["checked_in_at"] is None


@pytest.mark.parametrize("field,bad", [("full_name", ""), ("email", "nope"),
                                       ("organization", ""), ("phone", "abc")])
def test_validation_rejects_bad_input(app, client, field, bad):
    r = register(client, **{field: bad})
    assert r.status_code == 422 and rows(app) == []


def test_duplicate_email_rejected_case_insensitively(app, client):
    register(client)
    r = register(client, email="JANE@example.com")
    assert r.status_code == 422 and b"already registered" in r.data and len(rows(app)) == 1


def test_honeypot_blocks_bots(app, client):
    assert client.post("/register", data={**GOOD, "website": "x"}).status_code == 400


# 2. Unique QR per entry --------------------------------------------------------------
def test_unique_qr_png_created_per_attendee(app, client):
    register(client)
    register(client, email="bob@example.com", full_name="Bob Lee")
    a, b = rows(app)
    assert a["ticket_id"] != b["ticket_id"]
    pa = app.config["DATA_DIR"] / "qrcodes" / f"{a['ticket_id']}.png"
    pb = app.config["DATA_DIR"] / "qrcodes" / f"{b['ticket_id']}.png"
    assert pa.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" and pa.read_bytes() != pb.read_bytes()
    assert client.get(f"/ticket/{a['ticket_id']}/qr.png").mimetype == "image/png"


# 3. Email with embedded QR -----------------------------------------------------------
def test_email_has_inline_qr_and_attachment(app, client):
    register(client)
    (row,) = rows(app)
    assert row["email_status"] == "saved"  # no SMTP configured -> written to outbox
    msg = email.message_from_bytes(
        (app.config["DATA_DIR"] / "outbox" / f"{row['ticket_id']}.eml").read_bytes(), policy=policy.default)
    assert msg["To"] == GOOD["email"] and row["ticket_id"] in msg.get_body(("plain",)).get_content()
    html = msg.get_body(("html",)).get_content()
    cid = html.split("cid:")[1].split('"')[0]
    inline = [p for p in msg.walk() if p.get_content_type() == "image/png" and p["Content-ID"]]
    assert inline and inline[0]["Content-ID"].strip("<>") == cid
    assert len(list(msg.iter_attachments())) >= 1


def test_smtp_is_used_when_configured(tmp_path, monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, host, port, timeout): self.host = host
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def starttls(self): pass
        def login(self, u, p): sent.append(("login", u))
        def send_message(self, m): sent.append(("msg", m["To"]))

    monkeypatch.setattr("app.smtplib.SMTP", FakeSMTP)
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "1", "SMTP_HOST": "smtp.test",
                      "SMTP_USER": "me@test", "SMTP_PASSWORD": "pw", "EMAIL_ASYNC": False})
    app.test_client().post("/register", data=GOOD)
    assert ("msg", GOOD["email"]) in sent and rows(app)[0]["email_status"] == "sent"


# 4. Check-in -------------------------------------------------------------------------
def test_checkin_flow(app, client, staff):
    register(client)
    code = rows(app)[0]["ticket_id"]
    r = staff.post("/api/checkin", json={"code": code})
    assert r.status_code == 200 and r.json["status"] == "ok" and r.json["name"] == GOOD["full_name"]
    assert rows(app)[0]["checked_in_at"]
    r2 = staff.post("/api/checkin", json={"code": code.lower()})
    assert r2.status_code == 409 and r2.json["status"] == "duplicate"
    assert staff.post("/api/checkin", json={"code": "TKT-NOPE"}).json["status"] == "invalid"
    assert staff.post("/api/undo", json={"code": code}).json["status"] == "ok"
    assert rows(app)[0]["checked_in_at"] is None


def test_staff_routes_require_login(client):
    assert client.post("/api/checkin", json={"code": "x"}).status_code == 401
    assert client.get("/checkin").status_code == 302
    assert client.get("/admin").status_code == 302
    assert login(client, "wrong").status_code == 401


def test_csv_export_neutralises_formulas(app, client, staff):
    register(client, organization="=HYPERLINK(1)")
    assert "'=HYPERLINK(1)" in staff.get("/admin/export.csv").get_data(as_text=True)


# Pages render ------------------------------------------------------------------------
@pytest.mark.parametrize("path", ["/", "/register", "/event", "/login"])
def test_public_pages_render(client, path):
    r = client.get(path)
    assert r.status_code == 200 and b"device" in r.data


def test_event_view_shows_config_and_only_filled_items(client):
    html = client.get("/event").get_data(as_text=True)
    for key in ("date", "venue", "tickets"):
        assert f'id="panel-{key}"' in html
    assert 'id="panel-schedule"' not in html  # empty in event.json, so hidden


def test_event_json_rows_appear_when_filled(tmp_path, monkeypatch):
    f = tmp_path / "event.json"
    f.write_text('{"items":[{"key":"schedule","label":"Schedule","icon":"clock","color":"#16A34A","title":"Schedule","rows":[["09:00","Opening"]]}]}')
    monkeypatch.setenv("EVENT_FILE", str(f))
    html = create_app({"DATA_DIR": tmp_path / "d", "STAFF_PIN": "1"}).test_client().get("/event").get_data(as_text=True)
    assert 'id="panel-schedule"' in html and "Opening" in html


def test_ticket_page_shows_qr_and_id(app, client):
    register(client)
    code = rows(app)[0]["ticket_id"]
    html = client.get(f"/ticket/{code}").get_data(as_text=True)
    assert code in html and f"/ticket/{code}/qr.png" in html


def test_error_lines_render_on_the_screen(client):
    html = register(client, email="nope").get_data(as_text=True)
    assert 'id="email-err"' in html and "valid email" in html


def test_staff_pages_render_when_signed_in(staff):
    for p in ("/checkin", "/admin"):
        assert staff.get(p).status_code == 200


# Hardening ---------------------------------------------------------------------------
def test_email_link_uses_public_url(tmp_path):
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "1", "PUBLIC_URL": "https://events.example.com/"})
    app.test_client().post("/register", data=GOOD)
    row = rows(app)[0]
    msg = email.message_from_bytes(
        (tmp_path / "outbox" / f"{row['ticket_id']}.eml").read_bytes(), policy=policy.default)
    html = msg.get_body(("html",)).get_content()
    assert f'href="https://events.example.com/ticket/{row["ticket_id"]}"' in html


def test_login_locks_out_after_repeated_wrong_pins(tmp_path):
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "123456", "LOGIN_LIMIT": 3})
    c = app.test_client()
    assert [login(c, "000000").status_code for _ in range(3)] == [401, 401, 401]
    r = login(c, "123456")  # even the right PIN is refused while locked
    assert r.status_code == 429 and b"Too many attempts" in r.data


def test_successful_login_resets_the_counter(tmp_path):
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "123456", "LOGIN_LIMIT": 3})
    c = app.test_client()
    login(c, "0"); login(c, "0")
    assert login(c, "123456").status_code == 302
    c2 = app.test_client()
    assert login(c2, "0").status_code == 401


def test_registration_is_rate_limited_per_ip(tmp_path):
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "1", "REGISTER_LIMIT": 2})
    c = app.test_client()
    codes = [c.post("/register", data={**GOOD, "email": f"p{i}@example.com"}).status_code for i in range(3)]
    assert codes == [302, 302, 429]
    assert len(rows(app)) == 2  # the blocked attempt neither stored data nor sent mail


def test_csv_keeps_phone_numbers_but_neutralises_formulas(app, client, staff):
    register(client, organization="=1+1", full_name="-2+3 Mallory")
    out = staff.get("/admin/export.csv").get_data(as_text=True)
    assert "+1 415 555 0123" in out and "'+1 415" not in out
    assert "'=1+1" in out and "'-2+3 Mallory" in out


# Round 2: security, resilience, operations --------------------------------------------
def test_security_headers_and_no_store_on_staff_pages(staff, client):
    h = client.get("/").headers
    assert h["X-Frame-Options"] == "DENY" and h["X-Content-Type-Options"] == "nosniff"
    assert "frame-ancestors 'none'" in h["Content-Security-Policy"]
    assert staff.get("/admin").headers["Cache-Control"] == "no-store"


def test_login_requires_csrf_token(client):
    assert client.post("/login", data={"pin": "123456"}).status_code == 400
    assert client.post("/logout").status_code == 400


def test_static_urls_are_versioned(client):
    assert re.search(r"/static/style\.css\?v=\d+", client.get("/").get_data(as_text=True))


def test_generated_staff_pin_is_stable_across_workers(tmp_path):
    a = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": ""})
    b = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": ""})
    assert a.config["STAFF_PIN"] == b.config["STAFF_PIN"] != ""
    assert re.fullmatch(r"\d{6}", a.config["STAFF_PIN"])


def test_schema_migrates_and_old_databases_upgrade(tmp_path):
    from app import SCHEMA
    db_path = tmp_path / "event.db"
    con = sqlite3.connect(db_path)
    con.executescript(SCHEMA)  # a v0 database with no audit table
    con.close()
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "1"})
    con = sqlite3.connect(app.config["DB_PATH"])
    assert con.execute("PRAGMA user_version").fetchone()[0] == 4
    assert con.execute("SELECT name FROM sqlite_master WHERE name='audit'").fetchone()


def test_email_is_sent_in_the_background(tmp_path, monkeypatch):
    sent = []

    class SlowSMTP:
        def __init__(self, host, port, timeout): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def starttls(self): pass
        def login(self, u, p): pass
        def send_message(self, m): time.sleep(0.3); sent.append(m["To"])

    monkeypatch.setattr("app.smtplib.SMTP", SlowSMTP)
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "1", "SMTP_HOST": "smtp.test", "EMAIL_ASYNC": True})
    t0 = time.monotonic()
    r = app.test_client().post("/register", data=GOOD)
    assert r.status_code == 302 and time.monotonic() - t0 < 0.25  # did not wait for SMTP
    assert rows(app)[0]["email_status"] == "pending"
    for _ in range(40):
        if rows(app)[0]["email_status"] != "pending":
            break
        time.sleep(0.05)
    assert rows(app)[0]["email_status"] == "sent" and sent == [GOOD["email"]]


def test_capacity_is_enforced(tmp_path):
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "1", "CAPACITY": 1})
    c = app.test_client()
    assert register(c).status_code == 302
    r = register(c, email="second@example.com")
    assert r.status_code == 409 and b"Registration is full" in r.data and len(rows(app)) == 1
    assert b"Registration is full" in c.get("/register").data


def test_public_resend_sends_only_to_registered_address_and_never_reveals_it(app, client):
    register(client)
    code = rows(app)[0]["ticket_id"]
    eml = app.config["DATA_DIR"] / "outbox" / f"{code}.eml"
    eml.unlink()
    ok = client.post("/resend", data={"email": GOOD["email"]})
    unknown = client.post("/resend", data={"email": "nobody@example.com"})
    assert eml.exists()
    assert b"If that email is registered" in ok.data and b"If that email is registered" in unknown.data
    assert not list((app.config["DATA_DIR"] / "outbox").glob("*nobody*"))
    eml.unlink()
    client.post("/resend", data={"email": GOOD["email"]})  # same address again within 10 minutes
    assert not eml.exists()


def test_staff_resend_is_throttled(app, client, staff):
    register(client)
    code = rows(app)[0]["ticket_id"]
    assert staff.post("/api/resend", json={"code": code}).status_code == 200
    assert staff.post("/api/resend", json={"code": code}).status_code == 429


def test_delete_attendee_removes_data_and_is_audited(app, client, staff):
    register(client)
    code = rows(app)[0]["ticket_id"]
    qr = app.config["DATA_DIR"] / "qrcodes" / f"{code}.png"
    assert qr.exists()
    assert staff.post("/api/delete", json={"code": code}).json["status"] == "ok"
    assert rows(app) == [] and not qr.exists()
    assert client.get(f"/ticket/{code}").status_code == 404
    assert staff.post("/api/delete", json={"code": code}).status_code == 404
    con = sqlite3.connect(app.config["DB_PATH"])
    assert [r[0] for r in con.execute("SELECT action FROM audit ORDER BY id")] == ["register", "delete"]


def test_checkin_and_undo_are_audited_without_personal_data(app, client, staff):
    register(client)
    code = rows(app)[0]["ticket_id"]
    staff.post("/api/checkin", json={"code": code}); staff.post("/api/undo", json={"code": code})
    con = sqlite3.connect(app.config["DB_PATH"])
    entries = con.execute("SELECT action, ticket_id, actor, detail FROM audit ORDER BY id").fetchall()
    assert [e[0] for e in entries] == ["register", "checkin", "undo"]
    assert entries[0][2] == "attendee" and GOOD["email"] not in str(entries)


def test_offline_scans_keep_their_original_time_when_synced(app, client, staff):
    register(client); register(client, email="b@example.com"); register(client, email="c@example.com")
    a, b, c = [r["ticket_id"] for r in rows(app)]
    hour_ago = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds")
    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(timespec="seconds")
    staff.post("/api/checkin", json={"code": a, "at": hour_ago})
    staff.post("/api/checkin", json={"code": b, "at": future})
    staff.post("/api/checkin", json={"code": c, "at": "not a date"})
    got = {r["ticket_id"]: r["checked_in_at"] for r in rows(app)}
    assert got[a].startswith(hour_ago[:16])  # honoured
    now_prefix = datetime.now(timezone.utc).isoformat(timespec="minutes")[:13]
    assert got[b].startswith(now_prefix) and got[c].startswith(now_prefix)  # future/garbage -> now


# Round 3: caching, lockout fairness, proxies, email retries ------------------------------------
def test_ticket_pages_and_qr_are_never_cached(app, client):
    register(client)
    code = rows(app)[0]["ticket_id"]
    for path in (f"/ticket/{code}", f"/ticket/{code}/qr.png", "/resend"):
        h = client.get(path).headers
        assert h["Cache-Control"] == "private, no-store" and "Expires" not in h, path


def test_known_staff_device_cannot_be_locked_out_by_strangers(tmp_path):
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "123456", "LOGIN_LIMIT": 3})
    staff_phone = app.test_client()
    assert login(staff_phone).status_code == 302
    token = staff_phone.get_cookie("staff_device").value

    stranger = app.test_client()  # same IP in tests, like someone on the venue Wi-Fi
    for _ in range(3):
        login(stranger, "000000")
    assert login(stranger, "123456").status_code == 429  # strangers are locked out...

    returning = app.test_client()
    returning.set_cookie("staff_device", token)
    assert login(returning).status_code == 302  # ...but a known staff device still gets in

    forged = app.test_client()
    forged.set_cookie("staff_device", "not-a-real-token")
    assert login(forged, "123456").status_code == 429  # a forged cookie bypasses nothing


def test_known_devices_still_have_a_limit_and_still_need_the_pin(tmp_path):
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "123456", "LOGIN_LIMIT": 2})
    first = app.test_client()
    login(first)
    token = first.get_cookie("staff_device").value
    thief = app.test_client()
    thief.set_cookie("staff_device", token)
    assert [login(thief, "000000").status_code for _ in range(8)] == [401] * 8  # 2 x 4 attempts
    assert login(thief, "123456").status_code == 429


def test_proxy_without_trust_proxy_is_flagged_to_staff(app, client, staff):
    client.get("/", headers={"X-Forwarded-For": "203.0.113.9"})
    assert b"Check your setup" in staff.get("/admin").data


def test_no_warning_without_a_proxy(app, client, staff):
    client.get("/")
    assert b"Check your setup" not in staff.get("/admin").data


def test_trust_proxy_gives_each_visitor_their_own_limits(tmp_path, monkeypatch):
    monkeypatch.setenv("TRUST_PROXY", "1")
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "123456", "LOGIN_LIMIT": 2})
    c = app.test_client()
    proxy = {"REMOTE_ADDR": "10.0.0.1"}

    def attempt(ip, pin):
        html = c.get("/login", environ_overrides=proxy, headers={"X-Forwarded-For": ip}).get_data(as_text=True)
        token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
        return c.post("/login", data={"pin": pin, "name": "Test Staff", "csrf_token": token}, environ_overrides=proxy,
                      headers={"X-Forwarded-For": ip}).status_code

    assert [attempt("198.51.100.1", "000000") for _ in range(2)] == [401, 401]
    assert attempt("198.51.100.1", "123456") == 429  # that visitor is locked out...
    assert attempt("198.51.100.2", "123456") == 302  # ...a different visitor is not


class FlakySMTP:
    """SMTP stand-in whose first `fail_first` sends raise; counts every attempt."""
    attempts = 0
    fail_first = 0

    def __init__(self, host, port, timeout): pass
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def starttls(self): pass
    def login(self, u, p): pass

    def send_message(self, m):
        FlakySMTP.attempts += 1
        if FlakySMTP.attempts <= FlakySMTP.fail_first:
            raise OSError("smtp down")


def smtp_app(tmp_path, monkeypatch, fail_first):
    FlakySMTP.attempts, FlakySMTP.fail_first = 0, fail_first
    monkeypatch.setattr("app.smtplib.SMTP", FlakySMTP)
    return create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "1", "SMTP_HOST": "smtp.test", "EMAIL_ASYNC": False})


def test_failed_email_is_retried_after_a_backoff(tmp_path, monkeypatch):
    app = smtp_app(tmp_path, monkeypatch, fail_first=1)
    app.test_client().post("/register", data=GOOD)
    assert rows(app)[0]["email_status"] == "failed" and rows(app)[0]["email_attempts"] == 1
    assert app.retry_pending_emails() == 0  # too soon: backs off 2 minutes
    later = datetime.now(timezone.utc) + timedelta(minutes=3)
    assert app.retry_pending_emails(later) == 1
    assert rows(app)[0]["email_status"] == "sent"
    assert app.retry_pending_emails(later + timedelta(hours=1)) == 0  # nothing left to do


def test_retries_give_up_after_five_attempts(tmp_path, monkeypatch):
    app = smtp_app(tmp_path, monkeypatch, fail_first=999)
    app.test_client().post("/register", data=GOOD)
    base = datetime.now(timezone.utc)
    for i in range(1, 12):
        app.retry_pending_emails(base + timedelta(hours=3 * i))
    assert FlakySMTP.attempts == 5 and rows(app)[0]["email_status"] == "failed"


def test_emails_stuck_in_pending_are_picked_up(tmp_path, monkeypatch):
    app = smtp_app(tmp_path, monkeypatch, fail_first=0)
    app.test_client().post("/register", data=GOOD)
    long_ago = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(timespec="seconds")
    con = sqlite3.connect(app.config["DB_PATH"])
    con.execute("UPDATE attendees SET email_status='pending', email_attempts=0, email_attempt_at=?", (long_ago,))
    con.commit(); con.close()
    FlakySMTP.attempts = 0
    assert app.retry_pending_emails() == 1 and rows(app)[0]["email_status"] == "sent"


def test_an_email_being_sent_right_now_is_left_alone(tmp_path, monkeypatch):
    app = smtp_app(tmp_path, monkeypatch, fail_first=0)
    app.test_client().post("/register", data=GOOD)
    recent = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat(timespec="seconds")
    con = sqlite3.connect(app.config["DB_PATH"])
    con.execute("UPDATE attendees SET email_status='sending', email_attempt_at=?", (recent,))
    con.commit(); con.close()
    FlakySMTP.attempts = 0
    assert app.retry_pending_emails() == 0 and FlakySMTP.attempts == 0


# Round 4: health check, privacy notice and consent, data purge ------------------------------------
def test_healthz_reports_up_without_leaking_anything(client):
    r = client.get("/healthz")
    assert r.status_code == 200 and r.json == {"status": "ok"} and r.headers["Cache-Control"] == "no-store"


def test_healthz_reports_503_when_the_database_is_broken(app, client, monkeypatch):
    def boom(*a, **k): raise sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr("app.sqlite3.connect", boom)
    assert client.get("/healthz").status_code == 503


def test_registration_requires_consent(app, client):
    r = client.post("/register", data=FIELDS)  # box not ticked
    assert r.status_code == 422 and b'id="consent-err"' in r.data and rows(app) == []


def test_consent_is_recorded_with_time_and_notice_version(app, client, staff):
    from app import PRIVACY_VERSION
    register(client)
    row = rows(app)[0]
    assert row["consent_version"] == PRIVACY_VERSION and row["consent_at"]
    csv_out = staff.get("/admin/export.csv").get_data(as_text=True)
    assert "consent_at_utc,consent_version" in csv_out and PRIVACY_VERSION in csv_out


def test_form_keeps_the_tick_when_other_fields_are_wrong(client):
    html = register(client, email="nope").get_data(as_text=True)
    assert re.search(r'id="consent"[^>]*checked', html)


def test_privacy_page_describes_the_data_and_uses_the_configured_contact(tmp_path):
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "1", "PRIVACY_CONTACT": "privacy@example.org",
                      "ORGANIZER_NAME": "Example Org", "SMTP_HOST": "smtp.example.net"})
    html = app.test_client().get("/privacy").get_data(as_text=True)
    for needle in ("full name", "phone number", "privacy@example.org", "Example Org", "smtp.example.net", "No analytics"):
        assert needle in html


def test_privacy_link_is_on_every_page_and_in_the_email(app, client):
    assert 'href="/privacy"' in client.get("/").get_data(as_text=True)
    register(client)
    code = rows(app)[0]["ticket_id"]
    msg = email.message_from_bytes(
        (app.config["DATA_DIR"] / "outbox" / f"{code}.eml").read_bytes(), policy=policy.default)
    assert "/privacy" in msg.get_body(("html",)).get_content()


def test_admin_warns_until_a_privacy_contact_is_set(tmp_path):
    for contact, expect in (("", True), ("privacy@example.org", False)):
        app = create_app({"DATA_DIR": tmp_path / (contact or "none"), "STAFF_PIN": "123456", "PRIVACY_CONTACT": contact})
        c = app.test_client(); login(c)
        assert (b"Set a privacy contact" in c.get("/admin").data) is expect


def test_purge_dry_run_then_delete_removes_everything_for_old_attendees(app, client):
    register(client); register(client, email="new@example.com")
    old, new = [r["ticket_id"] for r in rows(app)]
    con = sqlite3.connect(app.config["DB_PATH"])
    con.execute("UPDATE attendees SET created_at='2020-01-01T00:00:00+00:00' WHERE ticket_id=?", (old,))
    con.commit(); con.close()
    qr, eml = (app.config["DATA_DIR"] / "qrcodes" / f"{old}.png"), (app.config["DATA_DIR"] / "outbox" / f"{old}.eml")
    runner = app.test_cli_runner()

    dry = runner.invoke(args=["purge", "--days", "30"])
    assert "1 attendee(s)" in dry.output and "Dry run" in dry.output and len(rows(app)) == 2

    done = runner.invoke(args=["purge", "--days", "30", "--yes"])
    assert "Deleted 1" in done.output
    assert [r["ticket_id"] for r in rows(app)] == [new]
    assert not qr.exists() and not eml.exists()
    con = sqlite3.connect(app.config["DB_PATH"])
    assert con.execute("SELECT COUNT(*) FROM audit WHERE ticket_id=?", (old,)).fetchone()[0] == 0
    assert con.execute("SELECT detail FROM audit WHERE action='purge'").fetchone()


# Round 5: walk-in registration ---------------------------------------------------------------
def walkin(staff_client, **over):
    html = staff_client.get("/walkin").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    return staff_client.post("/walkin", data={**GOOD, "csrf_token": token, **over})


def test_walkin_needs_staff_sign_in(client):
    assert client.get("/walkin").status_code == 302
    assert client.post("/walkin", data=GOOD).status_code == 302


def test_walkin_registers_checks_in_and_emails(app, staff):
    r = walkin(staff)
    assert r.status_code == 302 and "/walkin?done=TKT-" in r.headers["Location"]
    (row,) = rows(app)
    assert row["checked_in_at"] and row["consent_at"] and row["email_status"] == "saved"
    assert (app.config["DATA_DIR"] / "outbox" / f"{row['ticket_id']}.eml").exists()
    con = sqlite3.connect(app.config["DB_PATH"])
    assert [r[0] for r in con.execute("SELECT action FROM audit ORDER BY id")] == ["walkin"]
    done = staff.get(r.headers["Location"]).get_data(as_text=True)
    assert row["ticket_id"] in done and "Jane Appleseed" in done and f"/ticket/{row['ticket_id']}/qr.png" in done


def test_scanning_a_walkin_ticket_later_is_reported_as_already_in(app, staff):
    walkin(staff)
    code = rows(app)[0]["ticket_id"]
    r = staff.post("/api/checkin", json={"code": code})
    assert r.status_code == 409 and r.json["status"] == "duplicate"


def test_walkin_requires_the_privacy_confirmation(app, staff):
    r = walkin(staff, consent="")
    assert r.status_code == 422 and b"has seen the privacy notice" in r.data and rows(app) == []


def test_walkin_rejects_duplicate_email_and_bad_input(app, staff):
    walkin(staff)
    dup = walkin(staff)
    assert dup.status_code == 422 and b"already registered" in dup.data and len(rows(app)) == 1
    assert walkin(staff, email="nope", full_name="x").status_code == 422


def test_walkin_respects_capacity(tmp_path):
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "123456", "CAPACITY": 1})
    c = app.test_client(); login(c)
    assert walkin(c).status_code == 302
    full = walkin(c, email="b@example.com")
    assert full.status_code == 409 and b"Registration is full" in full.data


def test_walkin_requires_a_csrf_token(app, staff):
    assert staff.post("/walkin", data=GOOD).status_code == 400 and rows(app) == []


def test_scanner_page_offers_walkin_and_undo(staff):
    html = staff.get("/checkin").get_data(as_text=True)
    assert 'href="/walkin"' in html and 'id="undo-last"' in html


def test_walkin_form_submits_without_the_transmit_delay(staff):
    assert "data-instant" in staff.get("/walkin").get_data(as_text=True)


# Round 6: people, edits, backups, search, hygiene --------------------------------------------
def add_attendees(app, n, phone_fn=lambda i: f"+1 415 555 {i:04d}"):
    con = sqlite3.connect(app.config["DB_PATH"])
    for i in range(n):
        con.execute(
            "INSERT INTO attendees (ticket_id, full_name, email, organization, phone, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (f"TKT-{i:012X}", f"Person {i:03d}", f"p{i}@example.com", "Org" if i % 2 else "Other", phone_fn(i),
             f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}+00:00"))
    con.commit(); con.close()


def test_staff_must_give_their_name_and_it_is_recorded(app, client):
    html = client.get("/login").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    no_name = client.post("/login", data={"pin": "123456", "name": " ", "csrf_token": token})
    assert no_name.status_code == 422 and b"Enter your name" in no_name.data
    c = app.test_client(); assert login(c).status_code == 302
    register(client)
    code = rows(app)[0]["ticket_id"]
    c.post("/api/checkin", json={"code": code})
    con = sqlite3.connect(app.config["DB_PATH"])
    actor = con.execute("SELECT actor FROM audit WHERE action='checkin'").fetchone()[0]
    assert actor.startswith("Test Staff @ ")


def test_staff_sessions_expire(tmp_path):
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "123456", "STAFF_SESSION_HOURS": 2})
    c = app.test_client()
    cookie = login(c).headers.getlist("Set-Cookie")
    session_cookie = next(h for h in cookie if h.startswith("session="))
    assert "Expires=" in session_cookie  # a real expiry, not a browser-session cookie
    assert app.permanent_session_lifetime == timedelta(hours=2)


def test_edit_requires_staff_and_csrf(app, client, staff):
    register(client)
    code = rows(app)[0]["ticket_id"]
    assert client.get(f"/admin/edit/{code}").status_code == 302
    assert staff.post(f"/admin/edit/{code}", data={**FIELDS}).status_code == 400


def edit(staff_client, code, **over):
    html = staff_client.get(f"/admin/edit/{code}").get_data(as_text=True)
    token = re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)
    return staff_client.post(f"/admin/edit/{code}", data={**FIELDS, **over, "csrf_token": token})


def test_editing_fixes_details_and_audits_only_field_names(app, client, staff):
    register(client)
    code = rows(app)[0]["ticket_id"]
    r = edit(staff, code, organization="New Org", phone="+63 917 000 9999")
    assert r.status_code == 302
    row = rows(app)[0]
    assert row["organization"] == "New Org" and row["phone"] == "+63 917 000 9999" and row["email"] == FIELDS["email"]
    con = sqlite3.connect(app.config["DB_PATH"])
    detail = con.execute("SELECT detail FROM audit WHERE action='edit'").fetchone()[0]
    assert detail == "changed: organization, phone" and "New Org" not in detail


def test_changing_the_email_sends_the_ticket_to_the_new_address(app, client, staff):
    register(client, email="typo@exmaple.com")
    code = rows(app)[0]["ticket_id"]
    eml = app.config["DATA_DIR"] / "outbox" / f"{code}.eml"
    eml.unlink()
    edit(staff, code, email="right@example.com")
    msg = email.message_from_bytes(eml.read_bytes(), policy=policy.default)
    assert msg["To"] == "right@example.com" and rows(app)[0]["email_attempts"] == 1


def test_editing_cannot_take_another_attendees_email_and_validates(app, client, staff):
    register(client); register(client, email="other@example.com")
    first = rows(app)[0]["ticket_id"]
    clash = edit(staff, first, email="other@example.com")
    assert clash.status_code == 422 and b"already uses this email" in clash.data
    assert edit(staff, first, full_name="x").status_code == 422
    assert staff.get("/admin/edit/TKT-NOPE").status_code == 404


def test_backup_command_writes_a_usable_copy_and_prunes(app, client):
    register(client)
    runner = app.test_cli_runner()
    app.config["BACKUP_KEEP"] = 2
    for stamp in ("20200101-000000", "20200102-000000", "20200103-000000"):
        (app.config["DATA_DIR"] / "backups").mkdir(exist_ok=True)
        (app.config["DATA_DIR"] / "backups" / f"event-{stamp}.db").write_bytes(b"old")
    out = runner.invoke(args=["backup"])
    assert "Backup written to" in out.output
    files = sorted((app.config["DATA_DIR"] / "backups").glob("event-*.db"))
    assert len(files) == 2  # pruned to BACKUP_KEEP, newest kept
    newest = files[-1]
    assert oct(newest.stat().st_mode & 0o777) == "0o600"
    con = sqlite3.connect(newest)
    assert con.execute("SELECT email FROM attendees").fetchone()[0] == GOOD["email"]


def test_rate_limiter_does_not_grow_without_bound(monkeypatch):
    from app import RateLimiter
    clock = {"t": 1000.0}
    monkeypatch.setattr("app.time.monotonic", lambda: clock["t"])
    rl = RateLimiter()
    for i in range(2000):
        rl.wait_seconds(("login", f"ip{i}"), 5, 900)  # just looking: must not store anything
    assert rl.hits == {}
    for i in range(RateLimiter.SWEEP_EVERY - 1):
        rl.add(("login", f"ip{i}"), 900)
    assert len(rl.hits) == RateLimiter.SWEEP_EVERY - 1
    clock["t"] += 1000  # everything has expired
    rl.add(("login", "late"), 900)  # the 500th add triggers a sweep
    assert list(rl.hits) == [("login", "late")]


def test_admin_paginates_and_searches_everyone(tmp_path):
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "123456", "PAGE_SIZE": 50})
    add_attendees(app, 120)
    c = app.test_client(); login(c)
    p1, p3 = c.get("/admin").get_data(as_text=True), c.get("/admin?page=3").get_data(as_text=True)
    assert p1.count("data-code=") == 50 and p3.count("data-code=") == 20
    assert "page 1 of 3" in p1 and 'rel="next"' in p1 and 'rel="prev"' not in p1
    assert c.get("/admin?page=999").get_data(as_text=True).count("data-code=") == 20  # clamped
    assert c.get("/admin?page=abc").get_data(as_text=True).count("data-code=") == 50
    hit = c.get("/admin?q=Person 117").get_data(as_text=True)  # on page 3, found without paging
    assert hit.count("data-code=") == 1 and "Person 117" in hit
    assert c.get("/admin?q=%25").get_data(as_text=True).count("data-code=") == 0  # '%' is literal, not a wildcard
    assert b"NO MATCHES" in c.get("/admin?q=zzzz").data


def test_same_phone_on_two_registrations_is_flagged(tmp_path):
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "123456"})
    add_attendees(app, 3, phone_fn=lambda i: ["0917 123 4567", "+63 917 123 4567", "+63 918 000 0000"][i])
    c = app.test_client(); login(c)
    html = c.get("/admin").get_data(as_text=True)
    assert html.count("Duplicate?") == 2  # the two with the same number, whatever the formatting


def test_admin_warns_about_tickets_that_could_not_be_emailed(app, client, staff):
    register(client)
    con = sqlite3.connect(app.config["DB_PATH"])
    con.execute("UPDATE attendees SET email_status='failed'"); con.commit(); con.close()
    assert b"1 ticket could not be emailed" in staff.get("/admin").data


def test_csp_blocks_injected_style_blocks(client):
    csp = client.get("/").headers["Content-Security-Policy"]
    assert "style-src 'self';" in csp and "style-src-attr 'unsafe-inline'" in csp
    assert "style-src 'self' 'unsafe-inline'" not in csp


def test_ticket_page_has_a_print_button(app, client):
    register(client)
    code = rows(app)[0]["ticket_id"]
    assert 'id="print-btn"' in client.get(f"/ticket/{code}").get_data(as_text=True)


def test_actions_are_written_to_the_log(app, client, staff, caplog):
    import logging
    register(client)
    code = rows(app)[0]["ticket_id"]
    with caplog.at_level(logging.INFO, logger="events"):
        staff.post("/api/checkin", json={"code": code})
    assert any("audit action=checkin" in r.getMessage() and code in r.getMessage() for r in caplog.records)


# Round 7: go-live tooling ----------------------------------------------------------------------
READY = {"PUBLIC_URL": "https://events.example.org", "SMTP_HOST": "smtp.test", "SMTP_USER": "me@test",
         "SMTP_PASSWORD": "pw", "MAIL_FROM": "tickets@example.org", "EVENT_NAME": "Spring Meetup",
         "EVENT_DATE": "5 May, 6pm", "EVENT_LOCATION": "Town Hall", "PRIVACY_CONTACT": "privacy@example.org",
         "ORGANIZER_NAME": "Example Org", "EMAIL_ASYNC": False}


def levels(results):
    return [lv for lv, _ in results]


def test_doctor_passes_a_fully_configured_install(tmp_path, monkeypatch):
    monkeypatch.setenv("STAFF_PIN", "483920"); monkeypatch.setenv("TRUST_PROXY", "1")
    monkeypatch.setattr("app.smtplib.SMTP", FlakySMTP); FlakySMTP.attempts, FlakySMTP.fail_first = 0, 0
    app = create_app({"DATA_DIR": tmp_path, **READY})
    results = app.run_doctor()
    assert "fail" not in levels(results), results
    assert any("SMTP login" in m and lv == "ok" for lv, m in results)


def test_doctor_lists_everything_still_to_do(tmp_path, monkeypatch):
    monkeypatch.setenv("STAFF_PIN", "123456"); monkeypatch.delenv("TRUST_PROXY", raising=False)
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "123456"})
    text = " | ".join(m for lv, m in app.run_doctor(check_smtp=False) if lv == "fail")
    for needle in ("STAFF_PIN is easy to guess", "PUBLIC_URL is not set", "PRIVACY_CONTACT is not set", "SMTP_HOST is not set"):
        assert needle in text
    runner = app.test_cli_runner()
    r = runner.invoke(args=["doctor", "--skip-smtp"])
    assert r.exit_code == 1 and "to fix" in r.output


def test_doctor_reports_a_broken_mail_login(tmp_path, monkeypatch):
    class BadLogin(FlakySMTP):
        def login(self, u, p): raise OSError("535 bad credentials")
    monkeypatch.setenv("STAFF_PIN", "483920")
    monkeypatch.setattr("app.smtplib.SMTP", BadLogin)
    app = create_app({"DATA_DIR": tmp_path, **READY})
    assert any(lv == "fail" and "535 bad credentials" in m for lv, m in app.run_doctor())


def test_doctor_flags_test_data_and_missing_consent(app, client):
    register(client, email="someone@example.com")
    con = sqlite3.connect(app.config["DB_PATH"])
    con.execute("UPDATE attendees SET consent_at=NULL"); con.commit(); con.close()
    msgs = " | ".join(m for lv, m in app.run_doctor(check_smtp=False) if lv == "warn")
    assert "no consent record" in msgs and "look like test data" in msgs


def test_test_email_sends_a_sample_ticket_and_cleans_up(tmp_path, monkeypatch):
    sent = []
    class Rec(FlakySMTP):
        def send_message(self, m): sent.append(m)
    monkeypatch.setattr("app.smtplib.SMTP", Rec)
    app = create_app({"DATA_DIR": tmp_path, **READY})
    r = app.test_cli_runner().invoke(args=["test-email", "me@inbox.test"])
    assert r.exit_code == 0 and "Sent to me@inbox.test" in r.output
    msg = sent[0]
    assert msg["To"] == "me@inbox.test"
    html = msg.get_body(("html",)).get_content()
    assert "https://events.example.org/ticket/TKT-TEST00000000" in html and "cid:" in html
    assert not (tmp_path / "qrcodes" / "TKT-TEST00000000.png").exists()  # no stray fake ticket


def test_test_email_without_smtp_says_nothing_was_sent(app):
    r = app.test_cli_runner().invoke(args=["test-email", "me@inbox.test"])
    assert r.exit_code == 0 and "nothing was sent" in r.output


def test_test_email_reports_why_sending_failed(tmp_path, monkeypatch):
    class Down(FlakySMTP):
        def send_message(self, m): raise OSError("connection refused")
    monkeypatch.setattr("app.smtplib.SMTP", Down)
    app = create_app({"DATA_DIR": tmp_path, **READY})
    r = app.test_cli_runner().invoke(args=["test-email", "me@inbox.test"])
    assert r.exit_code == 1 and "connection refused" in r.output
    assert app.test_cli_runner().invoke(args=["test-email", "not-an-email"]).exit_code != 0


def test_the_smoke_test_script_passes_against_a_running_server(tmp_path, monkeypatch, capsys):
    import importlib.util, threading
    from pathlib import Path
    from werkzeug.serving import make_server
    spec = importlib.util.spec_from_file_location("smoke", Path(__file__).resolve().parent.parent / "scripts" / "smoke_test.py")
    smoke = importlib.util.module_from_spec(spec); spec.loader.exec_module(smoke)
    app = create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "483920"})
    server = make_server("127.0.0.1", 0, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("STAFF_PIN", "483920")
    monkeypatch.setattr("sys.argv", ["smoke_test.py", f"http://127.0.0.1:{server.server_port}"])
    smoke.failures.clear()
    try:
        assert smoke.main() == 0
    finally:
        server.shutdown()
    assert "All checks passed" in capsys.readouterr().out and rows(app) == []  # it cleaned up after itself


# Round 8: hosting files stay in step with the app --------------------------------------------------
def test_render_url_is_used_for_links_unless_public_url_is_set(tmp_path, monkeypatch):
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://my-app.onrender.com")
    assert create_app({"DATA_DIR": tmp_path / "a", "STAFF_PIN": "1"}).config["PUBLIC_URL"] == "https://my-app.onrender.com"
    monkeypatch.setenv("PUBLIC_URL", "https://tickets.example.org")
    assert create_app({"DATA_DIR": tmp_path / "b", "STAFF_PIN": "1"}).config["PUBLIC_URL"] == "https://tickets.example.org"


def test_render_blueprint_only_sets_things_the_app_reads():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    blueprint = (root / "render.yaml").read_text()
    source = (root / "app.py").read_text()
    keys = re.findall(r"^\s+- key: (\w+)", blueprint, re.M)
    assert keys, "no env vars found in render.yaml"
    for key in keys:
        assert f'"{key}"' in source, f"render.yaml sets {key} but app.py never reads it"
    assert "healthCheckPath: /healthz" in blueprint and "startCommand: gunicorn app:app" in blueprint
    assert re.search(r"key: DATA_DIR[^\n]*\n\s+value: /var/data", blueprint) and "mountPath: /var/data" in blueprint


def test_python_version_file_matches_what_ci_tests():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    version = (root / ".python-version").read_text().strip()
    assert f'"{version}"' in (root / ".github" / "workflows" / "tests.yml").read_text()


# Round 9: Vercel -----------------------------------------------------------------------------------
def test_vercel_refuses_to_start_without_a_database(tmp_path, monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        create_app({"DATA_DIR": tmp_path, "DATABASE_URL": "", "STAFF_PIN": "1"})


def test_retry_task_is_closed_without_a_secret(client):
    assert client.get("/tasks/retry-emails", headers={"Authorization": "Bearer "}).status_code == 401


def test_every_icon_the_pages_link_to_exists(client):
    html = client.get("/").get_data(as_text=True)
    icons = re.findall(r'<link rel="(?:apple-touch-)?icon" href="([^"]+)"', html)
    assert len(icons) == 3
    for url in icons + ["/favicon.ico"]:
        assert client.get(url).status_code == 200, url
