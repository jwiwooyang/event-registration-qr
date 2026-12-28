"""Postgres storage, used only when DATABASE_URL is set (e.g. on Vercel, which has no permanent disk).

The rest of the app is written against Python's sqlite3 module. `connect()` returns a small wrapper with the same
surface (execute, executemany, `with con:` transactions, rows readable by name or position, sqlite3 exceptions),
so there is one set of queries for both databases.
"""
from __future__ import annotations

import re
import secrets
import sqlite3
import time

import psycopg

SCHEMA_VERSION = 4  # keep in step with len(MIGRATIONS) + 1 in app.py
SETUP_LOCK, CAPACITY_LOCK, RATE_LOCK = 72011, 72012, 72013

SCHEMA = """
CREATE TABLE IF NOT EXISTS attendees (
    id               BIGSERIAL PRIMARY KEY,
    ticket_id        TEXT NOT NULL UNIQUE,
    full_name        TEXT NOT NULL,
    email            TEXT NOT NULL,
    organization     TEXT NOT NULL,
    phone            TEXT NOT NULL,
    created_at       TEXT NOT NULL,
    email_status     TEXT NOT NULL DEFAULT 'pending',
    checked_in_at    TEXT,
    email_attempts   INTEGER NOT NULL DEFAULT 0,
    email_attempt_at TEXT,
    consent_at       TEXT,
    consent_version  TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS attendees_email_key ON attendees (lower(email));
CREATE TABLE IF NOT EXISTS audit (
    id BIGSERIAL PRIMARY KEY, at TEXT NOT NULL, action TEXT NOT NULL,
    ticket_id TEXT, actor TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS rate_hits (key TEXT NOT NULL, at DOUBLE PRECISION NOT NULL, expires DOUBLE PRECISION NOT NULL);
CREATE INDEX IF NOT EXISTS rate_hits_key ON rate_hits (key, at);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class Row(tuple):
    """Like sqlite3.Row: row["name"] and row[0] both work."""

    def __new__(cls, names, values):
        row = super().__new__(cls, values)
        row._names = names
        return row

    def __getitem__(self, key):
        if isinstance(key, str):
            try:
                return super().__getitem__(self._names[key])
            except KeyError:
                raise IndexError(f"No item with that key: {key}") from None
        return super().__getitem__(key)

    def keys(self):
        return list(self._names)


def _row_factory(cursor):
    names = {c.name: i for i, c in enumerate(cursor.description or [])}
    return lambda values: Row(names, values)


def translate(sql: str) -> str:
    """SQLite placeholders (? and ?1) and case-insensitive LIKE, in Postgres terms."""
    sql = sql.replace("%", "%%")
    sql = re.sub(r"\?(\d+)", r"%(p\1)s", sql)
    return re.sub(r"\bLIKE\b", "ILIKE", sql.replace("?", "%s"))


class Connection:
    def __init__(self, url: str):
        try:
            # prepare_threshold=None: poolers such as Neon's cannot keep prepared statements between transactions.
            self._con = psycopg.connect(url, row_factory=_row_factory, prepare_threshold=None, connect_timeout=10)
        except psycopg.Error as exc:
            raise sqlite3.OperationalError(str(exc)) from exc

    def execute(self, sql: str, args=()):
        params = {f"p{i}": v for i, v in enumerate(args, 1)} if re.search(r"\?\d", sql) else tuple(args)
        try:
            return self._con.execute(translate(sql), params)
        except psycopg.IntegrityError as exc:
            raise sqlite3.IntegrityError(str(exc)) from exc
        except psycopg.Error as exc:
            raise sqlite3.OperationalError(str(exc)) from exc

    def executemany(self, sql: str, seq):
        for args in seq:
            self.execute(sql, args)

    def executescript(self, sql: str):
        self._con.execute(sql)

    def lock(self, number: int):
        """Make other transactions that take the same lock wait until this one ends."""
        self.execute("SELECT pg_advisory_xact_lock(?)", (number,))

    def commit(self):
        self._con.commit()

    def close(self):
        self._con.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, *_):
        self._con.rollback() if exc_type else self._con.commit()
        return False


def setup(con: Connection):
    """Create the tables once. Several instances may start at the same moment, so it is done under a lock."""
    with con:
        if con.execute("SELECT to_regclass('meta')").fetchone()[0]:
            row = con.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
            if row and int(row[0]) >= SCHEMA_VERSION:
                return
    with con:
        con.lock(SETUP_LOCK)
        con.executescript(SCHEMA)
        con.execute("INSERT INTO meta (key, value) VALUES ('schema_version', ?)"
                    " ON CONFLICT (key) DO UPDATE SET value=excluded.value", (str(SCHEMA_VERSION),))


def shared_value(con: Connection, key: str, make) -> str:
    """A value generated once and then shared by every instance (session key, generated PIN)."""
    with con:
        row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        if not row:
            con.execute("INSERT INTO meta (key, value) VALUES (?,?) ON CONFLICT (key) DO NOTHING", (key, make()))
            row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0]


class RateLimiter:
    """Same interface as the in-memory limiter in app.py, but shared by every instance through the database."""

    def __init__(self, get_con):
        self.get_con = get_con

    @staticmethod
    def _key(key) -> str:
        return "|".join(map(str, key))

    def _wait(self, con, key, limit, window) -> float:
        t = time.time()
        n, first = con.execute("SELECT COUNT(*), MIN(at) FROM rate_hits WHERE key=? AND at > ?",
                               (self._key(key), t - window)).fetchone()
        return window - (t - first) if n >= limit else 0

    def _add(self, con, key, window):
        t = time.time()
        con.execute("INSERT INTO rate_hits (key, at, expires) VALUES (?,?,?)", (self._key(key), t, t + window))
        if secrets.randbelow(50) == 0:
            con.execute("DELETE FROM rate_hits WHERE expires < ?", (t,))

    def wait_seconds(self, key, limit, window) -> float:
        with self.get_con() as con:
            return self._wait(con, key, limit, window)

    def add(self, key, window):
        with self.get_con() as con:
            self._add(con, key, window)

    def take(self, key, limit, window) -> float:
        """Check and count in one step, so a burst of parallel requests cannot slip past the limit."""
        with self.get_con() as con:
            con.lock(RATE_LOCK)
            wait = self._wait(con, key, limit, window)
            if not wait:
                self._add(con, key, window)
            return wait

    def clear(self, key):
        with self.get_con() as con:
            con.execute("DELETE FROM rate_hits WHERE key=?", (self._key(key),))
