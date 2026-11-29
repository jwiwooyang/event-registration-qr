import email
import sqlite3
from email import policy

import pytest

from app import create_app

GOOD = {"full_name": "Jane Appleseed", "email": "jane@example.com",
        "organization": "Acme Inc.", "phone": "+1 415 555 0123"}


@pytest.fixture
def app(tmp_path):
    return create_app({"DATA_DIR": tmp_path, "STAFF_PIN": "123456", "TESTING": True})


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def staff(app):
    c = app.test_client()
    c.post("/login", data={"pin": "123456"})
    return c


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
    assert (row["full_name"], row["email"], row["organization"], row["phone"]) == tuple(GOOD.values())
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
                      "SMTP_USER": "me@test", "SMTP_PASSWORD": "pw"})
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
    assert client.post("/login", data={"pin": "wrong"}).status_code == 401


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
