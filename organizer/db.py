"""SQLite storage for the club: players, courts, events, matches, blocks, proposals and messages."""
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SETTINGS_FILE = ROOT / ".env"

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS players (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, rating INTEGER NOT NULL DEFAULT 1200,
    phone TEXT DEFAULT '', email TEXT DEFAULT '', language TEXT DEFAULT 'en',
    availability TEXT NOT NULL DEFAULT '{}', active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS courts (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, indoor INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL, format TEXT NOT NULL, start_date TEXT NOT NULL,
    end_date TEXT NOT NULL, settings TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL DEFAULT 'active',
    created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS entries (
    event_id INTEGER NOT NULL, player_id INTEGER NOT NULL, seed INTEGER, position INTEGER, grp TEXT,
    PRIMARY KEY (event_id, player_id));
CREATE TABLE IF NOT EXISTS matches (
    id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL, round INTEGER NOT NULL, label TEXT NOT NULL,
    a INTEGER, b INTEGER, feed_a INTEGER, feed_b INTEGER, court_id INTEGER, start TEXT,
    status TEXT NOT NULL DEFAULT 'scheduled', score TEXT DEFAULT '', winner INTEGER, version INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS blocks (
    id INTEGER PRIMARY KEY, court_id INTEGER, player_id INTEGER, start TEXT NOT NULL, end TEXT NOT NULL,
    reason TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS proposals (
    id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP, summary TEXT NOT NULL,
    plan TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', source TEXT DEFAULT 'staff');
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY, player_id INTEGER NOT NULL, match_id INTEGER, text TEXT NOT NULL,
    language TEXT DEFAULT 'en', status TEXT NOT NULL DEFAULT 'ready', channel TEXT DEFAULT '',
    created TEXT DEFAULT CURRENT_TIMESTAMP, sent TEXT);
CREATE TABLE IF NOT EXISTS log (
    id INTEGER PRIMARY KEY, time TEXT DEFAULT CURRENT_TIMESTAMP, actor TEXT, text TEXT);
"""

DEFAULTS = {"club_name": "Riverside Tennis Club", "open": "07:00", "close": "22:00", "slot_minutes": "90",
            "latitude": "31.5204", "longitude": "74.3587", "rain_threshold": "60"}


def path():
    return Path(os.environ.get("ORGANIZER_DB", DATA / "club.db"))


def connect():
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(target, timeout=30, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


@contextmanager
def session():
    """A connection with one transaction: everything inside is saved together or not at all."""
    connection = connect()
    try:
        connection.execute("BEGIN IMMEDIATE")
        yield connection
        connection.execute("COMMIT")
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()


def init():
    connection = connect()
    try:
        connection.executescript(SCHEMA)
    finally:
        connection.close()
    with session() as c:
        for key, value in DEFAULTS.items():
            c.execute("INSERT OR IGNORE INTO settings VALUES (?, ?)", (key, value))


def settings(c):
    return {row["key"]: row["value"] for row in c.execute("SELECT * FROM settings")}


def rows(c, sql, *args):
    return [dict(r) for r in c.execute(sql, args)]


def one(c, sql, *args):
    found = c.execute(sql, args).fetchone()
    return dict(found) if found else None


def player(c, player_id):
    found = one(c, "SELECT * FROM players WHERE id = ?", player_id)
    if found:
        found["availability"] = json.loads(found["availability"] or "{}")
    return found


def players(c, active_only=True):
    out = rows(c, "SELECT * FROM players" + (" WHERE active = 1" if active_only else "") + " ORDER BY rating DESC, name")
    for p in out:
        p["availability"] = json.loads(p["availability"] or "{}")
    return out


def log(c, actor, text):
    c.execute("INSERT INTO log (actor, text) VALUES (?, ?)", (actor, text))


def load_env():
    if SETTINGS_FILE.exists():
        for line in SETTINGS_FILE.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() and not key.strip().startswith("#"):
                os.environ.setdefault(key.strip(), value.strip())


def save_env(key, value):
    lines = SETTINGS_FILE.read_text(encoding="utf-8").splitlines() if SETTINGS_FILE.exists() else []
    lines = [line for line in lines if line.partition("=")[0].strip() != key]
    if value:
        lines.append(f"{key}={value}")
        os.environ[key] = value
    else:
        os.environ.pop(key, None)
    SETTINGS_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
