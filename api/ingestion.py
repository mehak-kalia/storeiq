from __future__ import annotations
import json, uuid, logging
from datetime import datetime, timezone
from typing import List
from database import get_conn, DB_PATH

logger = logging.getLogger(__name__)


def _store_id(raw: dict) -> str:
    return raw.get("store_id") or raw.get("store_code") or "UNKNOWN"


def _visitor_id(raw: dict) -> str:
    return (raw.get("id_token") or
            (f"VIS_{raw['track_id']:06d}" if raw.get("track_id") else None) or
            f"VIS_{str(uuid.uuid4())[:6]}")


def _timestamp(raw: dict) -> str:
    return (raw.get("event_timestamp") or raw.get("event_time") or
            raw.get("queue_join_ts") or datetime.now(timezone.utc).isoformat())


def _make_event_id(raw: dict) -> str:
    key = f"{raw.get('event_type','')}:{_visitor_id(raw)}:{_timestamp(raw)}"
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, key))


def ingest_events(events: List[dict]) -> dict:
    conn = get_conn(DB_PATH)
    accepted = rejected = duplicate = 0
    errors = []

    for raw in events:
        try:
            etype      = str(raw.get("event_type", "")).lower()
            event_id   = raw.get("event_id") or _make_event_id(raw)
            store_id   = _store_id(raw)
            visitor_id = _visitor_id(raw)
            ts         = _timestamp(raw)
            is_staff   = int(bool(raw.get("is_staff", False)))
            camera_id  = raw.get("camera_id", "")
            zone_id    = raw.get("zone_id")
            zone_name  = raw.get("zone_name")
            zone_type  = raw.get("zone_type")
            confidence = raw.get("confidence")
            dwell_secs = None
            abandoned  = None

            if etype in ("queue_completed", "queue_abandoned"):
                abandoned = int(bool(raw.get("abandoned", etype == "queue_abandoned")))
                if raw.get("queue_join_ts") and raw.get("queue_exit_ts"):
                    try:
                        t1 = datetime.fromisoformat(raw["queue_join_ts"].replace("Z",""))
                        t2 = datetime.fromisoformat(raw["queue_exit_ts"].replace("Z",""))
                        dwell_secs = (t2 - t1).total_seconds()
                    except Exception:
                        pass

            try:
                conn.execute("""
                    INSERT INTO raw_events
                    (event_id,event_type,store_id,camera_id,visitor_id,timestamp_utc,
                     is_staff,zone_id,zone_name,zone_type,dwell_seconds,group_id,
                     group_size,abandoned,wait_seconds,queue_position,confidence,raw_json)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """, (event_id, etype, store_id, camera_id, visitor_id, ts, is_staff,
                      zone_id, zone_name, zone_type, dwell_secs,
                      raw.get("group_id"), raw.get("group_size"),
                      abandoned, raw.get("wait_seconds"), raw.get("queue_position_at_join"),
                      confidence, json.dumps(raw)))
                conn.commit()
                accepted += 1
                _update_session(conn, etype, store_id, visitor_id, ts,
                                is_staff, zone_type, raw.get("group_id"))
            except Exception as e:
                if "UNIQUE constraint" in str(e):
                    duplicate += 1
                else:
                    raise

        except Exception as e:
            rejected += 1
            errors.append({"raw": str(raw)[:120], "error": str(e)})
            logger.warning(f"Rejected event: {e}")

    conn.close()
    return {"accepted": accepted, "rejected": rejected,
            "duplicate": duplicate, "errors": errors}


def _update_session(conn, etype, store_id, visitor_id, ts,
                    is_staff, zone_type, group_id):
    existing = conn.execute(
        "SELECT * FROM sessions WHERE store_id=? AND visitor_id=? AND exit_time IS NULL",
        (store_id, visitor_id)
    ).fetchone()

    if etype == "entry":
        is_reentry = 0
        if existing:
            conn.execute(
                "UPDATE sessions SET exit_time=?, is_reentry=1 WHERE session_id=?",
                (ts, existing["session_id"])
            )
            is_reentry = 1
        # Get session count for this visitor to determine seq
        seq = conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE store_id=? AND visitor_id=?",
            (store_id, visitor_id)
        ).fetchone()[0] + 1
        conn.execute("""
            INSERT INTO sessions
            (session_id,store_id,visitor_id,enter_time,is_staff,group_id,is_reentry,session_seq)
            VALUES (?,?,?,?,?,?,?,?)
        """, (str(uuid.uuid4()), store_id, visitor_id, ts, is_staff, group_id, is_reentry, seq))

    elif etype == "exit":
        if existing:
            try:
                t1 = datetime.fromisoformat(existing["enter_time"].replace("Z",""))
                t2 = datetime.fromisoformat(ts.replace("Z",""))
                dwell = (t2 - t1).total_seconds()
            except Exception:
                dwell = None
            conn.execute(
                "UPDATE sessions SET exit_time=?,dwell_seconds=? WHERE session_id=?",
                (ts, dwell, existing["session_id"])
            )

    elif zone_type == "BILLING" and existing:
        conn.execute(
            "UPDATE sessions SET reached_billing=1 WHERE session_id=?",
            (existing["session_id"],)
        )
    elif zone_type in ("SHELF", "DISPLAY", "FOH") and existing:
        conn.execute(
            "UPDATE sessions SET reached_floor=1 WHERE session_id=?",
            (existing["session_id"],)
        )
    elif etype == "queue_completed" and existing:
        conn.execute(
            "UPDATE sessions SET purchased=1 WHERE session_id=?",
            (existing["session_id"],)
        )

    conn.commit()
