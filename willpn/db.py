import contextlib
import json
import sqlite3
import threading

from .util import log, now

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS inbounds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    port INTEGER NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    sort INTEGER NOT NULL DEFAULT 0,
    options TEXT NOT NULL,
    up INTEGER NOT NULL DEFAULT 0,
    down INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    note TEXT NOT NULL DEFAULT '',
    external_id TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    uuid TEXT NOT NULL UNIQUE,
    password TEXT NOT NULL UNIQUE,
    sub_token TEXT NOT NULL UNIQUE,
    expires_at INTEGER,
    traffic_limit INTEGER NOT NULL DEFAULT 0,
    reset_days INTEGER NOT NULL DEFAULT 0,
    next_reset_at INTEGER,
    inbounds TEXT,
    up INTEGER NOT NULL DEFAULT 0,
    down INTEGER NOT NULL DEFAULT 0,
    online_at INTEGER,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS users_external ON users(external_id);
CREATE TABLE IF NOT EXISTS traffic (
    day TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    up INTEGER NOT NULL DEFAULT 0,
    down INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, user_id)
);
CREATE TABLE IF NOT EXISTS tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    hash TEXT NOT NULL UNIQUE,
    scope TEXT NOT NULL,
    expires_at INTEGER,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at INTEGER NOT NULL,
    type TEXT NOT NULL,
    data TEXT NOT NULL
);
"""


class DB:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.depth = 0
        self.conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=15)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)

    def all(self, sql, args=()):
        with self.lock:
            return [dict(row) for row in self.conn.execute(sql, args).fetchall()]

    def one(self, sql, args=()):
        rows = self.all(sql, args)
        return rows[0] if rows else None

    def execute(self, sql, args=()):
        with self.lock:
            return self.conn.execute(sql, args).lastrowid

    @contextlib.contextmanager
    def tx(self):
        with self.lock:
            if not self.depth:
                self.conn.execute("BEGIN IMMEDIATE")
            self.depth += 1
            try:
                yield self
            except BaseException:
                self.depth -= 1
                if not self.depth:
                    self.conn.execute("ROLLBACK")
                raise
            self.depth -= 1
            if not self.depth:
                self.conn.execute("COMMIT")

    def insert(self, table, row):
        sql = "INSERT INTO {} ({}) VALUES ({})".format(table, ",".join(row), ",".join("?" * len(row)))
        return self.execute(sql, list(row.values()))

    def update(self, table, row_id, row):
        if row:
            sql = "UPDATE {} SET {} WHERE id=?".format(table, ",".join(k + "=?" for k in row))
            self.execute(sql, list(row.values()) + [row_id])

    def get(self, key, default=None):
        row = self.one("SELECT value FROM kv WHERE key=?", (key,))
        return json.loads(row["value"]) if row else default

    def set(self, key, value):
        self.execute("INSERT OR REPLACE INTO kv (key,value) VALUES (?,?)", (key, json.dumps(value)))

    def event(self, event_type, **data):
        text = json.dumps(data, ensure_ascii=False)
        self.execute("INSERT INTO events (at,type,data) VALUES (?,?,?)", (now(), event_type, text))
        log("event {} {}".format(event_type, text))
