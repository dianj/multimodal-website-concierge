"""SQLite storage: versioned site snapshots and the ticket table (with in-place migrations)."""
import json
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from . import clock, config
from .site_state import DEFAULT_SITE_STATE, upgrade_state

# Version status values: 0 = active history, 1 = undone (available for redo), 2 = discarded redo branch
STATUS_ACTIVE, STATUS_UNDONE, STATUS_DISCARDED = 0, 1, 2

# The site this request works on (review T21.C2). Unset = config.SITE_ID. A context variable, so a future per-client
# route can set it for one request; it reaches the worker threads FastAPI runs tools in.
_site: ContextVar[str | None] = ContextVar("site_id", default=None)


def current_site() -> str:
    return _site.get() or config.SITE_ID


@contextmanager
def using_site(site_id: str):
    """Work on another site inside the block (its baseline is created on first use)."""
    token = _site.set(site_id)
    try:
        yield
    finally:
        _site.reset(token)

# Ticket fields added after the first version of the table (approval-only tickets).
TICKET_COLUMNS = {
    "type": "TEXT NOT NULL DEFAULT 'approval'",
    "title": "TEXT",
    "details": "TEXT",
    "status": "TEXT NOT NULL DEFAULT 'open'",
    "priority": "TEXT NOT NULL DEFAULT 'normal'",
    "updated_at": "TEXT",
    "evidence": "TEXT",     # approval tickets: the client's words and the sign-off gate's decision (JSON)
    "site_id": "TEXT NOT NULL DEFAULT 'default'",   # review T21.C2; rows from before belong to "default"
}

def connect():
    # Looked up on every call, so tests can point config.DB_PATH at a throwaway database.
    return sqlite3.connect(config.DB_PATH)

def init_db():
    conn = connect()
    conn.execute("""
        CREATE TABLE IF NOT EXISTS site_versions (
            version_id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            change_summary TEXT,
            state_json TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS change_tickets (
            ticket_id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT,
            version_id INTEGER,
            ticket_markdown TEXT
        )
    """)
    columns = [row[1] for row in conn.execute("PRAGMA table_info(site_versions)")]
    if "status" not in columns:
        conn.execute("ALTER TABLE site_versions ADD COLUMN status INTEGER NOT NULL DEFAULT 0")
    if "site_id" not in columns:
        conn.execute("ALTER TABLE site_versions ADD COLUMN site_id TEXT NOT NULL DEFAULT 'default'")
    # Ticket fields added after the first version of the table (approval-only tickets).
    ticket_columns = [row[1] for row in conn.execute("PRAGMA table_info(change_tickets)")]
    for name, ddl in TICKET_COLUMNS.items():
        if name not in ticket_columns:
            conn.execute(f"ALTER TABLE change_tickets ADD COLUMN {name} {ddl}")
    ensure_baseline(conn, current_site())
    conn.commit()
    conn.close()

def ensure_baseline(conn, site_id: str):
    """A site without versions starts from the default site."""
    if conn.execute("SELECT 1 FROM site_versions WHERE site_id = ? LIMIT 1", (site_id,)).fetchone() is None:
        conn.execute(
            "INSERT INTO site_versions (timestamp, change_summary, state_json, site_id) VALUES (?, ?, ?, ?)",
            (clock.now().isoformat(), "Initial website baseline", json.dumps(DEFAULT_SITE_STATE), site_id)
        )

def get_latest_state():
    site = current_site()
    conn = connect()
    query = ("SELECT version_id, state_json FROM site_versions WHERE status = ? AND site_id = ? "
             "ORDER BY version_id DESC LIMIT 1")
    row = conn.execute(query, (STATUS_ACTIVE, site)).fetchone()
    if row is None:                       # a site used for the first time
        ensure_baseline(conn, site)
        conn.commit()
        row = conn.execute(query, (STATUS_ACTIVE, site)).fetchone()
    conn.close()
    return row[0], upgrade_state(json.loads(row[1]))

def latest_version_read_only() -> int | None:
    """The active version id for the health check, or None when the site has none. Opens the database read-only, so
    a missing file raises instead of being created empty and an emptied table gets no new baseline."""
    uri = Path(config.DB_PATH).resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        row = conn.execute("SELECT version_id FROM site_versions WHERE status = ? AND site_id = ? "
                           "ORDER BY version_id DESC LIMIT 1", (STATUS_ACTIVE, current_site())).fetchone()
    finally:
        conn.close()
    return row[0] if row else None

def get_state(version_id: int) -> dict | None:
    """A stored version (any status), upgraded to the current schema."""
    conn = connect()
    row = conn.execute("SELECT state_json FROM site_versions WHERE version_id = ? AND site_id = ?",
                       (version_id, current_site())).fetchone()
    conn.close()
    return upgrade_state(json.loads(row[0])) if row else None

class StaleVersion(Exception):
    """The state was changed by someone else after this change read it (review T21.A7: lost updates)."""


@contextmanager
def write_transaction():
    """One writer at a time: BEGIN IMMEDIATE takes the write lock before reading, so a check and its write cannot
    interleave with another writer's."""
    conn = sqlite3.connect(config.DB_PATH, timeout=10, isolation_level=None)
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def latest_active_version(conn) -> int:
    return conn.execute("SELECT MAX(version_id) FROM site_versions WHERE status = ? AND site_id = ?",
                        (STATUS_ACTIVE, current_site())).fetchone()[0]


def save_new_state(new_state: dict, summary: str, parent: int | None = None):
    """Save a full snapshot. With `parent` (the version the change was made on) the save is refused with StaleVersion
    when another change was saved in between, instead of silently overwriting it."""
    with write_transaction() as conn:
        if parent is not None and latest_active_version(conn) != parent:
            raise StaleVersion(f"version {parent} is no longer the latest")
        # A new change after Undo invalidates the redo branch (kept in the DB for auditing).
        conn.execute("UPDATE site_versions SET status = ? WHERE status = ? AND site_id = ?",
                     (STATUS_DISCARDED, STATUS_UNDONE, current_site()))
        cur = conn.execute(
            "INSERT INTO site_versions (timestamp, change_summary, state_json, site_id) VALUES (?, ?, ?, ?)",
            (clock.now().isoformat(), summary, json.dumps(new_state), current_site())
        )
        return cur.lastrowid
