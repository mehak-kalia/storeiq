from __future__ import annotations
import os, csv, logging
from datetime import datetime, timezone, timedelta
from database import get_conn, DB_PATH

logger = logging.getLogger(__name__)
POS_CSV = os.getenv("POS_CSV", "/data/pos/pos_transactions.csv")


def get_store_metrics(store_id: str) -> dict:
    conn = get_conn(DB_PATH)

    sessions = conn.execute(
        "SELECT * FROM sessions WHERE store_id=? AND is_staff=0", (store_id,)
    ).fetchall()
    total_sessions  = len(sessions)
    unique_visitors = len(set(s["visitor_id"] for s in sessions))
    staff_count     = conn.execute(
        "SELECT COUNT(DISTINCT visitor_id) FROM sessions WHERE store_id=? AND is_staff=1",
        (store_id,)
    ).fetchone()[0]

    dwells    = [s["dwell_seconds"] for s in sessions if s["dwell_seconds"]]
    avg_dwell = round(sum(dwells) / len(dwells), 1) if dwells else 0.0

    # Zone-level avg dwell
    zone_dwells = {}
    zone_rows = conn.execute("""
        SELECT zone_name, AVG(dwell_seconds) as avg_d
        FROM raw_events
        WHERE store_id=? AND zone_name IS NOT NULL AND is_staff=0
          AND dwell_seconds IS NOT NULL
        GROUP BY zone_name
    """, (store_id,)).fetchall()
    for r in zone_rows:
        zone_dwells[r["zone_name"]] = round(r["avg_d"] or 0, 1)

    # Queue stats
    q_events = conn.execute("""
        SELECT COUNT(*) as total,
               SUM(CASE WHEN abandoned=1 THEN 1 ELSE 0 END) as aband
        FROM raw_events
        WHERE store_id=? AND event_type IN ('queue_completed','queue_abandoned')
    """, (store_id,)).fetchone()
    total_q    = q_events["total"] or 0
    abandon_r  = round((q_events["aband"] or 0) / total_q, 4) if total_q > 0 else 0.0

    # Live queue depth
    queue_depth = conn.execute("""
        SELECT COUNT(DISTINCT visitor_id) FROM raw_events
        WHERE store_id=? AND zone_type='BILLING' AND event_type='zone_entered'
          AND visitor_id NOT IN (
            SELECT visitor_id FROM raw_events
            WHERE store_id=? AND zone_type='BILLING' AND event_type='zone_exited'
          )
    """, (store_id, store_id)).fetchone()[0]

    conn.close()

    gmv, invoices = _pos_stats(store_id)
    purchased  = sum(1 for s in sessions if s["purchased"])
    conversion = round(purchased / unique_visitors, 4) if unique_visitors > 0 else 0.0

    return {
        "store_id":           store_id,
        "date":               datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        "unique_visitors":    unique_visitors,
        "total_sessions":     total_sessions,
        "conversion_rate":    conversion,
        "avg_dwell_seconds":  avg_dwell,
        "avg_dwell_per_zone": zone_dwells,
        "total_gmv":          round(gmv, 2),
        "total_invoices":     invoices,
        "queue_depth":        queue_depth,
        "abandonment_rate":   abandon_r,
        "staff_filtered":     staff_count,
        "last_updated":       datetime.now(timezone.utc).isoformat(),
    }


def get_funnel(store_id: str) -> dict:
    conn = get_conn(DB_PATH)
    sessions = conn.execute(
        "SELECT * FROM sessions WHERE store_id=? AND is_staff=0", (store_id,)
    ).fetchall()
    conn.close()

    entered       = len(sessions)
    unique_vis    = len(set(s["visitor_id"] for s in sessions))
    reached_floor = sum(1 for s in sessions if s["reached_floor"])
    reached_bill  = sum(1 for s in sessions if s["reached_billing"])
    purchased     = sum(1 for s in sessions if s["purchased"])

    def pct(n, d): return round(n / d, 4) if d > 0 else None
    def drop(a, b, d): return pct(max(0, a - b), d)

    return {
        "store_id": store_id,
        "unit":     "session",
        "note":     "Session-based. Re-entries do not double-count unique visitors.",
        "stages": [
            {"stage": "Entered store",       "count": entered,       "pct_of_entered": 1.0,                      "drop_off_pct": None},
            {"stage": "Browsed floor zones", "count": reached_floor, "pct_of_entered": pct(reached_floor, entered), "drop_off_pct": drop(entered, reached_floor, entered)},
            {"stage": "Reached billing",     "count": reached_bill,  "pct_of_entered": pct(reached_bill, entered),  "drop_off_pct": drop(reached_floor, reached_bill, entered)},
            {"stage": "Completed purchase",  "count": purchased,     "pct_of_entered": pct(purchased, entered),     "drop_off_pct": drop(reached_bill, purchased, entered)},
        ],
    }


def get_heatmap(store_id: str) -> dict:
    conn = get_conn(DB_PATH)
    rows = conn.execute("""
        SELECT zone_id, zone_name, zone_type,
               COUNT(DISTINCT visitor_id) AS visits,
               AVG(dwell_seconds)         AS avg_dwell
        FROM raw_events
        WHERE store_id=? AND zone_id IS NOT NULL AND is_staff=0
          AND event_type IN ('zone_entered','zone_exited','queue_completed','queue_abandoned')
        GROUP BY zone_id
    """, (store_id,)).fetchall()
    conn.close()

    zones    = [dict(r) for r in rows]
    if not zones:
        return {"store_id": store_id, "zones": []}
    max_v = max(z["visits"] for z in zones) or 1

    return {
        "store_id": store_id,
        "zones": [{
            "zone_id":            z["zone_id"] or "",
            "zone_name":          z["zone_name"] or "",
            "zone_type":          z["zone_type"] or "",
            "visit_count":        z["visits"],
            "avg_dwell_seconds":  round(z["avg_dwell"] or 0, 1),
            "normalized_score":   round(z["visits"] / max_v * 100, 1),
            "data_confidence":    "HIGH" if z["visits"] >= 20 else "LOW",
        } for z in zones],
    }


def get_anomalies(store_id: str) -> dict:
    conn  = get_conn(DB_PATH)
    now   = datetime.now(timezone.utc)
    now_s = now.isoformat()
    anomalies = []

    # 1. Queue spike
    queue_depth = conn.execute("""
        SELECT COUNT(DISTINCT visitor_id) FROM raw_events
        WHERE store_id=? AND zone_type='BILLING' AND event_type='zone_entered'
          AND visitor_id NOT IN (
            SELECT visitor_id FROM raw_events
            WHERE store_id=? AND zone_type='BILLING' AND event_type='zone_exited'
          )
    """, (store_id, store_id)).fetchone()[0]

    if queue_depth >= 5:
        anomalies.append({
            "anomaly_id":       f"QSPIKE_{store_id}",
            "type":             "BILLING_QUEUE_SPIKE",
            "severity":         "CRITICAL" if queue_depth >= 8 else "WARN",
            "description":      f"Live queue depth is {queue_depth} — exceeds threshold of 5",
            "suggested_action": "Deploy additional staff to billing counter immediately",
            "detected_at":      now_s,
            "store_id":         store_id,
            "metadata":         {"queue_depth": queue_depth},
        })

    # 2. High abandonment
    qe = conn.execute("""
        SELECT COUNT(*) AS total,
               SUM(CASE WHEN abandoned=1 THEN 1 ELSE 0 END) AS aband
        FROM raw_events
        WHERE store_id=? AND event_type IN ('queue_completed','queue_abandoned')
    """, (store_id,)).fetchone()
    if qe["total"] >= 3:
        ar = (qe["aband"] or 0) / qe["total"]
        if ar > 0.30:
            anomalies.append({
                "anomaly_id":       f"HABAND_{store_id}",
                "type":             "HIGH_ABANDONMENT",
                "severity":         "WARN",
                "description":      f"Queue abandonment rate is {ar:.0%} — above 30% threshold",
                "suggested_action": "Investigate wait times; consider express checkout lane",
                "detected_at":      now_s,
                "store_id":         store_id,
                "metadata":         {"abandonment_rate": round(ar, 3)},
            })

    # 3. Conversion drop — compare last hour vs rest of day
    sessions_all  = conn.execute(
        "SELECT COUNT(*) FROM sessions WHERE store_id=? AND is_staff=0", (store_id,)
    ).fetchone()[0]
    purchased_all = conn.execute(
        "SELECT COUNT(*) FROM sessions WHERE store_id=? AND is_staff=0 AND purchased=1", (store_id,)
    ).fetchone()[0]
    one_hour_ago  = (now - timedelta(hours=1)).isoformat()
    sessions_1h   = conn.execute(
        "SELECT COUNT(*) FROM sessions WHERE store_id=? AND is_staff=0 AND enter_time>=?",
        (store_id, one_hour_ago)
    ).fetchone()[0]
    purchased_1h  = conn.execute(
        "SELECT COUNT(*) FROM sessions WHERE store_id=? AND is_staff=0 AND purchased=1 AND enter_time>=?",
        (store_id, one_hour_ago)
    ).fetchone()[0]
    overall_cr = purchased_all / sessions_all if sessions_all > 0 else 0
    recent_cr  = purchased_1h  / sessions_1h  if sessions_1h  > 0 else 0
    if sessions_1h >= 5 and overall_cr > 0 and recent_cr < overall_cr * 0.5:
        anomalies.append({
            "anomaly_id":       f"CVDROP_{store_id}",
            "type":             "CONVERSION_DROP",
            "severity":         "WARN",
            "description":      f"Last-hour conversion {recent_cr:.1%} is <50% of daily avg {overall_cr:.1%}",
            "suggested_action": "Review billing queue and floor staff availability",
            "detected_at":      now_s,
            "store_id":         store_id,
            "metadata":         {"overall_conversion": round(overall_cr, 3), "recent_conversion": round(recent_cr, 3)},
        })

    # 4. Dead zone — no zone events in last 30 min
    last_zone = conn.execute(
        "SELECT MAX(timestamp_utc) FROM raw_events WHERE store_id=? AND zone_id IS NOT NULL",
        (store_id,)
    ).fetchone()[0]
    if last_zone:
        try:
            last_dt = datetime.fromisoformat(last_zone.replace("Z", "")).replace(tzinfo=timezone.utc)
            lag_min = (now - last_dt).total_seconds() / 60
            if lag_min > 30:
                anomalies.append({
                    "anomaly_id":       f"DEAD_{store_id}",
                    "type":             "DEAD_ZONE",
                    "severity":         "INFO",
                    "description":      f"No zone activity for {lag_min:.0f} minutes",
                    "suggested_action": "Verify camera feeds and pipeline health",
                    "detected_at":      now_s,
                    "store_id":         store_id,
                    "metadata":         {"lag_minutes": round(lag_min, 1)},
                })
        except Exception:
            pass

    conn.close()
    return {"store_id": store_id, "active_anomalies": anomalies, "count": len(anomalies)}


def get_health(store_ids: list) -> dict:
    conn = get_conn(DB_PATH)
    now  = datetime.now(timezone.utc)
    if not store_ids:
        rows = conn.execute("SELECT DISTINCT store_id FROM raw_events").fetchall()
        store_ids = [r[0] for r in rows] or ["ST1008"]

    stores = []
    for sid in store_ids:
        last = conn.execute(
            "SELECT MAX(timestamp_utc) FROM raw_events WHERE store_id=?", (sid,)
        ).fetchone()[0]
        lag_min = None
        feed_status = "NO_DATA"
        if last:
            try:
                last_dt = datetime.fromisoformat(last.replace("Z","")).replace(tzinfo=timezone.utc)
                lag_min = (now - last_dt).total_seconds() / 60
                feed_status = "STALE_FEED" if lag_min > 10 else "LIVE"
            except Exception:
                feed_status = "UNKNOWN"
        stores.append({
            "store_id":             sid,
            "status":               "ok",
            "last_event_timestamp": last,
            "feed_status":          feed_status,
            "lag_minutes":          round(lag_min, 1) if lag_min is not None else None,
        })

    conn.close()
    return {
        "service":      "store-intelligence-api",
        "status":       "ok",
        "stores":       stores,
        "last_checked": now.isoformat(),
    }


def _pos_stats(store_id: str) -> tuple:
    conn = get_conn(DB_PATH)
    row  = conn.execute(
        "SELECT COUNT(DISTINCT order_id) AS inv, SUM(total_amount) AS gmv FROM pos_transactions WHERE store_id=?",
        (store_id,)
    ).fetchone()
    conn.close()
    if row and row["inv"]:
        return (row["gmv"] or 0.0, row["inv"])
    # Fallback to CSV
    try:
        gmv = 0.0; orders = set()
        with open(POS_CSV) as f:
            for r in csv.DictReader(f):
                if r.get("store_id") == store_id:
                    orders.add(r.get("order_id",""))
                    gmv += float(r.get("total_amount", 0) or 0)
        return (gmv, len(orders))
    except Exception:
        return (0.0, 0)
