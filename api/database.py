from __future__ import annotations
import sqlite3, os, logging

logger = logging.getLogger(__name__)
DB_PATH = os.getenv("DB_PATH", "/data/events.db")


def get_conn(path: str = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db(path: str = DB_PATH) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = get_conn(path)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS raw_events (
            event_id        TEXT PRIMARY KEY,
            event_type      TEXT NOT NULL,
            store_id        TEXT NOT NULL,
            camera_id       TEXT,
            visitor_id      TEXT,
            timestamp_utc   TEXT NOT NULL,
            is_staff        INTEGER DEFAULT 0,
            zone_id         TEXT,
            zone_name       TEXT,
            zone_type       TEXT,
            dwell_seconds   REAL,
            group_id        TEXT,
            group_size      INTEGER,
            abandoned       INTEGER,
            wait_seconds    INTEGER,
            queue_position  INTEGER,
            confidence      REAL,
            raw_json        TEXT,
            inserted_at     TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS sessions (
            session_id      TEXT PRIMARY KEY,
            store_id        TEXT NOT NULL,
            visitor_id      TEXT NOT NULL,
            enter_time      TEXT,
            exit_time       TEXT,
            dwell_seconds   REAL,
            is_staff        INTEGER DEFAULT 0,
            reached_floor   INTEGER DEFAULT 0,
            reached_billing INTEGER DEFAULT 0,
            purchased       INTEGER DEFAULT 0,
            is_reentry      INTEGER DEFAULT 0,
            group_id        TEXT,
            session_seq     INTEGER DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS pos_transactions (
            order_id        TEXT PRIMARY KEY,
            store_id        TEXT NOT NULL,
            order_date      TEXT,
            order_time      TEXT,
            timestamp_utc   TEXT,
            product_id      TEXT,
            brand_name      TEXT,
            total_amount    REAL
        );

        CREATE INDEX IF NOT EXISTS idx_events_store    ON raw_events(store_id);
        CREATE INDEX IF NOT EXISTS idx_events_type     ON raw_events(event_type);
        CREATE INDEX IF NOT EXISTS idx_events_visitor  ON raw_events(visitor_id);
        CREATE INDEX IF NOT EXISTS idx_events_ts       ON raw_events(timestamp_utc);
        CREATE INDEX IF NOT EXISTS idx_sessions_store  ON sessions(store_id);
        CREATE INDEX IF NOT EXISTS idx_pos_store       ON pos_transactions(store_id);
    """)
    conn.commit()
    conn.close()
    logger.info(f"DB initialised at {path}")
