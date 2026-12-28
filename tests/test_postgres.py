"""The same journeys on Postgres. Skipped unless TEST_DATABASE_URL points at an empty throwaway database:

    TEST_DATABASE_URL=postgresql://user:pass@localhost/test pytest tests/test_postgres.py
"""
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import create_app
from test_app import FlakySMTP, GOOD, login

URL = os.getenv("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL is not set")


@pytest.fixture
def make(tmp_path):
    import pgdb
    con = pgdb.Connection(URL)
    with con:
        con.executescript("DROP TABLE IF EXISTS attendees, audit, rate_hits, meta")
    con.close()
    return lambda **over: create_app({"DATA_DIR": tmp_path, "DATABASE_URL": URL, "STAFF_PIN": "483920",
                                      "TESTING": True, **over})


def query(sql, args=()):
    import pgdb
    con = pgdb.Connection(URL)
    try:
        with con:
            return con.execute(sql, args).fetchall()
    finally:
        con.close()


def signed_in(app):
    c = app.test_client()
    assert login(c, "483920").status_code == 302
    return c


def join(app, email="jane@example.com", **over):
    r = app.test_client().post("/register", data={**GOOD, "email": email, **over})
    return r.headers["Location"].rsplit("/", 1)[1] if r.status_code == 302 else r


def test_register_ticket_and_check_in(make):
    app = make()
    code, staff = join(app), None
    page = app.test_client().get(f"/ticket/{code}")
    assert page.status_code == 200 and b"Jane" in page.data
    assert app.test_client().get(f"/ticket/{code}/qr.png").data[:4] == b"\x89PNG"
    staff = signed_in(app)
    assert staff.post("/api/checkin", json={"code": code}).json["checked_in"] == 1
    assert staff.post("/api/checkin", json={"code": code}).status_code == 409
    assert staff.post("/api/checkin", json={"code": "TKT-000000000000"}).status_code == 404
    assert staff.post("/api/undo", json={"code": code}).json["checked_in"] == 0
    assert staff.post("/api/delete", json={"code": code}).json["total"] == 0


def test_data_and_sessions_are_shared_between_instances(make):
    code = join(make())
    a, b = make(), make()
    assert b.test_client().get(f"/ticket/{code}").status_code == 200
    assert a.secret_key == b.secret_key and len(a.secret_key) >= 32


def test_generated_pin_is_shared_between_instances(make):
    a, b = make(STAFF_PIN=""), make(STAFF_PIN="")
    assert len(a.config["STAFF_PIN"]) == 6 and a.config["STAFF_PIN"] == b.config["STAFF_PIN"]


def test_duplicate_email_ignores_case(make):
    app = make()
    join(app)
    assert join(app, "JANE@Example.com").status_code == 422
    assert query("SELECT COUNT(*) FROM attendees")[0][0] == 1


def test_search_edit_walkin_and_export(make):
    app = make()
    code = join(app)
    join(app, "bob@example.org", full_name="Bob_100% Jones")
    staff = signed_in(app)
    found = staff.get("/admin?q=jane").get_data(as_text=True)
    assert "jane@example.com" in found and "bob@example.org" not in found
    found = staff.get("/admin?q=b_100%25").get_data(as_text=True)
    assert "bob@example.org" in found and "jane@example.com" not in found
    with staff.session_transaction() as s:
        token = s.setdefault("csrf", "t" * 20)
    form = {**GOOD, "csrf_token": token}
    assert staff.post(f"/admin/edit/{code}", data={**form, "email": "BOB@example.org"}).status_code == 422
    assert staff.post(f"/admin/edit/{code}", data={**form, "email": "new@example.com"}).status_code == 302
    assert staff.post("/walkin", data={**form, "email": "door@example.com"}).status_code == 302
    assert "new@example.com" in staff.get("/admin/export.csv").get_data(as_text=True)
    assert staff.get("/admin").status_code == 200


def test_capacity_holds_when_people_register_at_once(make):
    app = make(CAPACITY=3, REGISTER_LIMIT=100)
    with ThreadPoolExecutor(10) as pool:
        list(pool.map(lambda i: join(app, f"p{i}@example.com"), range(10)))
    assert query("SELECT COUNT(*) FROM attendees")[0][0] == 3


def test_pin_guesses_are_counted_across_instances_and_in_parallel(make):
    apps = [make(LOGIN_LIMIT=5), make(LOGIN_LIMIT=5)]
    with ThreadPoolExecutor(10) as pool:
        codes = list(pool.map(lambda i: login(apps[i % 2].test_client(), "000001").status_code, range(12)))
    assert codes.count(401) == 5 and codes.count(429) == 7


def test_a_right_pin_clears_the_count(make):
    app = make(LOGIN_LIMIT=2)
    for _ in range(3):
        assert login(app.test_client(), "000001").status_code == 401
        assert login(app.test_client(), "483920").status_code == 302


def test_scheduled_retry_sends_failed_tickets(make, monkeypatch):
    monkeypatch.setattr("app.smtplib.SMTP", FlakySMTP)
    FlakySMTP.attempts, FlakySMTP.fail_first = 0, 1
    app = make(SMTP_HOST="smtp.test", CRON_SECRET="s" * 20)
    join(app)
    assert query("SELECT email_status FROM attendees")[0][0] == "failed"
    query_update = "UPDATE attendees SET email_attempt_at='2020-01-01T00:00:00+00:00' RETURNING id"
    query(query_update)
    c = app.test_client()
    assert c.get("/tasks/retry-emails").status_code == 401
    assert c.get("/tasks/retry-emails", headers={"Authorization": "Bearer " + "x" * 20}).status_code == 401
    assert c.get("/tasks/retry-emails", headers={"Authorization": "Bearer " + "s" * 20}).json["retried"] == 1
    assert query("SELECT email_status FROM attendees")[0]["email_status"] == "sent"


def test_doctor_purge_and_healthz(make):
    app = make()
    join(app)
    assert app.test_client().get("/healthz").json == {"status": "ok"}
    assert not [m for lv, m in app.run_doctor(check_smtp=False) if "Database problem" in m]
    query("UPDATE attendees SET created_at='2020-01-01T00:00:00+00:00' RETURNING id")
    assert "Deleted 1" in app.test_cli_runner().invoke(args=["purge", "--days", "30", "--yes"]).output
    assert "pg_dump" in app.test_cli_runner().invoke(args=["backup"]).output


def test_on_vercel(make, monkeypatch):
    monkeypatch.setenv("VERCEL", "1"); monkeypatch.setenv("VERCEL_ENV", "production")
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "my-event.vercel.app")
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    app = make(RESEND_WAIT=0.3)
    assert app.config["PUBLIC_URL"] == "https://my-event.vercel.app"
    page = app.test_client().get(f"/ticket/{join(app)}").get_data(as_text=True)
    assert "not sending emails yet" in page and "We've emailed" not in page
    for address in ("jane@example.com", "nobody@example.com"):
        assert app.test_client().post("/resend", data={"email": address}).status_code == 200
