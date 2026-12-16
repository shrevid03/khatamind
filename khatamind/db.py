"""SQLite persistence: the digital khata (ledger), catalogue, orders, payments,
escalations, scheduled follow-ups and an audit timeline."""
from __future__ import annotations

import json
from contextlib import contextmanager
import sqlite3
import threading
import time
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
  phone TEXT PRIMARY KEY, name TEXT, language TEXT DEFAULT 'hinglish',
  contact_id TEXT, stage TEXT DEFAULT 'new', credit_limit REAL,
  reminder_consent INTEGER DEFAULT 0, segment TEXT DEFAULT 'new',
  source TEXT, created_at REAL, last_seen_at REAL
);
CREATE TABLE IF NOT EXISTS ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT, phone TEXT, ts REAL,
  kind TEXT,              -- opening | credit_sale | upi_sale | payment | adjustment
  amount REAL,            -- +ve increases udhaar, -ve reduces it (payments)
  items TEXT, ref TEXT, source TEXT,
  status TEXT DEFAULT 'confirmed',   -- confirmed | pending_confirm | disputed | rejected
  confidence REAL DEFAULT 1.0, note TEXT
);
CREATE TABLE IF NOT EXISTS products (
  sku TEXT PRIMARY KEY, name TEXT, name_hi TEXT, unit TEXT, price REAL, stock REAL,
  category TEXT, aliases TEXT
);
CREATE TABLE IF NOT EXISTS orders (
  id INTEGER PRIMARY KEY AUTOINCREMENT, phone TEXT, items TEXT, total REAL,
  pay_mode TEXT, status TEXT, fingerprint TEXT, created_at REAL, guardian TEXT
);
CREATE TABLE IF NOT EXISTS payments (
  ref TEXT PRIMARY KEY, phone TEXT, order_id INTEGER, amount REAL, status TEXT,
  link TEXT, created_at REAL, paid_at REAL, provider_txn TEXT, reminded INTEGER DEFAULT 0,
  provider TEXT DEFAULT 'simulated', provider_link_id TEXT, short_url TEXT
);
CREATE TABLE IF NOT EXISTS webhook_events (
  id TEXT PRIMARY KEY, provider TEXT, ts REAL
);
CREATE TABLE IF NOT EXISTS escalations (
  id INTEGER PRIMARY KEY AUTOINCREMENT, phone TEXT, kind TEXT, summary TEXT,
  payload TEXT, status TEXT DEFAULT 'open', created_at REAL, resolved_at REAL, resolution TEXT
);
CREATE TABLE IF NOT EXISTS outbox (     -- every business message and its delivery state
  id INTEGER PRIMARY KEY AUTOINCREMENT, phone TEXT, kind TEXT, text TEXT, dedupe_key TEXT UNIQUE,
  status TEXT,            -- queued | attempted | accepted | retrying | failed | cancelled
  attempts INTEGER DEFAULT 0, next_attempt_at REAL, last_error TEXT, channel TEXT, meta TEXT,
  created_at REAL, updated_at REAL
);
CREATE TABLE IF NOT EXISTS jobs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, phone TEXT, kind TEXT, due_at REAL,
  payload TEXT, status TEXT DEFAULT 'pending'
);
CREATE TABLE IF NOT EXISTS timeline (
  id INTEGER PRIMARY KEY AUTOINCREMENT, phone TEXT, ts REAL, actor TEXT, step TEXT, detail TEXT, trace TEXT
);
CREATE TABLE IF NOT EXISTS metrics (
  name TEXT PRIMARY KEY, value REAL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS waitlist (
  id INTEGER PRIMARY KEY AUTOINCREMENT, phone TEXT, sku TEXT, qty REAL, created_at REAL,
  status TEXT DEFAULT 'waiting', notified_at REAL, order_id INTEGER, note TEXT
);
CREATE TABLE IF NOT EXISTS feedback (
  id INTEGER PRIMARY KEY AUTOINCREMENT, phone TEXT, order_id INTEGER, rating INTEGER, comment TEXT, ts REAL
);
CREATE TABLE IF NOT EXISTS traces (
  id TEXT PRIMARY KEY, phone TEXT, ts REAL, channel TEXT, input TEXT, intent TEXT, engine TEXT,
  reply TEXT, total_ms REAL, steps TEXT
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY, value TEXT, updated_at REAL, updated_by TEXT
);
CREATE TABLE IF NOT EXISTS khata_uploads (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, engine TEXT, rows INTEGER, low_conf INTEGER,
  raw TEXT
);
"""


_ctx = threading.local()


def current_trace() -> str | None:
    return getattr(_ctx, "trace", None)


def set_trace(trace_id: str | None) -> None:
    _ctx.trace = trace_id


class DB:
    def __init__(self, path: str = ":memory:"):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self._tx_depth = 0
        with self.lock:
            self.conn.executescript(SCHEMA)
            self._migrate()

    def _migrate(self) -> None:
        """Tiny forward-only migrations for databases created by older versions."""
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(timeline)")}
        if "trace" not in cols:
            self.conn.execute("ALTER TABLE timeline ADD COLUMN trace TEXT")
        wcols = {r[1] for r in self.conn.execute("PRAGMA table_info(waitlist)")}
        for col, ddl in (("order_id", "INTEGER"), ("note", "TEXT")):
            if col not in wcols:
                self.conn.execute(f"ALTER TABLE waitlist ADD COLUMN {col} {ddl}")
        pcols = {r[1] for r in self.conn.execute("PRAGMA table_info(payments)")}
        for col, ddl in (("provider", "TEXT DEFAULT 'simulated'"), ("provider_link_id", "TEXT"), ("short_url", "TEXT")):
            if col not in pcols:
                self.conn.execute(f"ALTER TABLE payments ADD COLUMN {col} {ddl}")
        self.conn.commit()

    # generic -----------------------------------------------------------------
    def q(self, sql: str, args: tuple = ()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql: str, args: tuple = ()) -> dict | None:
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def x(self, sql: str, args: tuple = ()) -> int:
        with self.lock:
            cur = self.conn.execute(sql, args)
            if not self._tx_depth:
                self.conn.commit()
            return cur.lastrowid or cur.rowcount

    def n(self, sql: str, args: tuple = ()) -> int:
        """Run an UPDATE/DELETE and return how many rows it changed (used for atomic claims)."""
        with self.lock:
            cur = self.conn.execute(sql, args)
            if not self._tx_depth:
                self.conn.commit()
            return cur.rowcount

    @contextmanager
    def tx(self):
        """All-or-nothing block: holds the lock, commits at the end, rolls back on any exception.
        Nested tx() calls join the outer transaction."""
        with self.lock:
            outer = self._tx_depth == 0
            if outer:
                self.conn.commit()  # flush anything pending so the rollback scope is exactly this block
            self._tx_depth += 1
            try:
                yield self
            except BaseException:
                self._tx_depth -= 1
                if outer:
                    self.conn.rollback()
                raise
            else:
                self._tx_depth -= 1
                if outer:
                    self.conn.commit()

    # customers -----------------------------------------------------------------
    def customer(self, phone: str) -> dict | None:
        return self.one("SELECT * FROM customers WHERE phone=?", (phone,))

    def upsert_customer(self, phone: str, **f: Any) -> dict:
        now = time.time()
        if not self.customer(phone):
            self.x("INSERT INTO customers(phone, created_at, last_seen_at) VALUES (?,?,?)", (phone, now, now))
        if f:
            cols = ", ".join(f"{k}=?" for k in f)
            self.x(f"UPDATE customers SET {cols} WHERE phone=?", (*f.values(), phone))
        return self.customer(phone)

    def customers(self) -> list[dict]:
        return self.q("SELECT * FROM customers ORDER BY name")

    def find_customer_by_name(self, name: str) -> dict | None:
        name = name.strip().lower()
        for c in self.customers():
            if (c["name"] or "").lower() == name:
                return c
        for c in self.customers():
            if name and name in (c["name"] or "").lower():
                return c
        return None

    # ledger --------------------------------------------------------------------------
    def add_entry(self, phone: str, kind: str, amount: float, *, items: Any = None, ref: str = "",
                  source: str = "whatsapp", status: str = "confirmed", confidence: float = 1.0,
                  note: str = "", ts: float | None = None) -> int:
        return self.x(
            "INSERT INTO ledger(phone, ts, kind, amount, items, ref, source, status, confidence, note)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (phone, ts or time.time(), kind, round(amount, 2), json.dumps(items or []), ref, source,
             status, confidence, note))

    def balance(self, phone: str) -> float:
        r = self.one("SELECT COALESCE(SUM(amount),0) b FROM ledger WHERE phone=? AND status='confirmed'", (phone,))
        return round(r["b"], 2)

    def statement(self, phone: str, limit: int = 10) -> list[dict]:
        rows = self.q("SELECT * FROM ledger WHERE phone=? AND status IN ('confirmed','disputed','pending_confirm')"
                      " ORDER BY ts DESC LIMIT ?", (phone, limit))
        for r in rows:
            r["items"] = json.loads(r["items"] or "[]")
        return rows

    # products ------------------------------------------------------------------------
    def products(self) -> list[dict]:
        rows = self.q("SELECT * FROM products ORDER BY category, name")
        for r in rows:
            r["aliases"] = json.loads(r["aliases"] or "[]")
        return rows

    def product(self, sku: str) -> dict | None:
        return self.one("SELECT * FROM products WHERE sku=?", (sku,))

    # jobs ----------------------------------------------------------------------------
    def schedule(self, phone: str, kind: str, delay_s: float, payload: dict | None = None) -> int:
        if current_trace():
            self.log(phone, "scheduler", f"schedule:{kind}", f"in {delay_s:.0f}s {json.dumps(payload or {})}")
        return self.x("INSERT INTO jobs(phone, kind, due_at, payload) VALUES (?,?,?,?)",
                      (phone, kind, time.time() + delay_s, json.dumps(payload or {})))

    def cancel_jobs(self, phone: str, kinds: tuple[str, ...]) -> None:
        self.x(f"UPDATE jobs SET status='cancelled' WHERE phone=? AND status='pending' AND kind IN "
               f"({','.join('?' * len(kinds))})", (phone, *kinds))

    def due_jobs(self, now: float | None = None) -> list[dict]:
        rows = self.q("SELECT * FROM jobs WHERE status='pending' AND due_at<=? ORDER BY due_at",
                      (now if now is not None else time.time(),))
        for r in rows:
            r["payload"] = json.loads(r["payload"] or "{}")
        return rows

    def finish_job(self, job_id: int, status: str = "done") -> None:
        self.x("UPDATE jobs SET status=? WHERE id=?", (status, job_id))

    # audit + metrics ---------------------------------------------------------------
    def log(self, phone: str, actor: str, step: str, detail: str = "") -> None:
        self.x("INSERT INTO timeline(phone, ts, actor, step, detail, trace) VALUES (?,?,?,?,?,?)",
               (phone, time.time(), actor, step, detail[:1500], current_trace()))

    def timeline(self, phone: str | None = None, limit: int = 300) -> list[dict]:
        if phone:
            return self.q("SELECT * FROM timeline WHERE phone=? ORDER BY id", (phone,))
        return self.q("SELECT * FROM timeline ORDER BY id DESC LIMIT ?", (limit,))

    def counter(self, name: str) -> float:
        r = self.one("SELECT value FROM metrics WHERE name=?", (name,))
        return r["value"] if r else 0

    def incr(self, name: str, by: float = 1) -> None:
        self.x("INSERT INTO metrics(name, value) VALUES (?,?) ON CONFLICT(name) DO UPDATE SET value=value+?",
               (name, by, by))

    def setting(self, key: str, default: str | None = None) -> str | None:
        r = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return r["value"] if r else default

    def set_setting(self, key: str, value: str, by: str = "owner") -> None:
        self.x("INSERT INTO settings(key, value, updated_at, updated_by) VALUES (?,?,?,?) ON CONFLICT(key) DO "
               "UPDATE SET value=excluded.value, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
               (key, value, time.time(), by))

    def metrics(self) -> dict:
        return {r["name"]: r["value"] for r in self.q("SELECT * FROM metrics")}
