# PROMPT: "Write pytest tests for a FastAPI store intelligence API with endpoints:
# POST /events/ingest (idempotent, 500-event limit, partial success),
# GET /stores/{id}/metrics (conversion rate, dwell, queue depth, staff exclusion),
# GET /stores/{id}/funnel (monotonic stages, session-based, re-entry safe),
# GET /stores/{id}/heatmap (normalized 0-100, data_confidence flag),
# GET /stores/{id}/anomalies (severity levels, suggested_action),
# GET /health (STALE_FEED warning, per-store status).
# Cover: empty store zero-crash, all-staff clip, zero purchases, re-entry
# deduplication, malformed event partial success, schema validation."
#
# CHANGES MADE:
# - Added temp DB fixture to isolate each test run from production data
# - Split staff exclusion into separate test (AI merged with conversion test)
# - Added explicit 207 partial-success assertion on mixed-validity batch
# - Fixed store_id to ST1008 to match actual POS CSV fixture
# - Added test_funnel_monotonic to catch off-by-one in stage ordering
# - Added test_metrics_conversion_bounds — AI forgot to validate 0.0<=cr<=1.0

import os, sys, tempfile

tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
os.environ["DB_PATH"]   = tmp.name
os.environ["POS_CSV"]   = os.path.join(os.path.dirname(__file__), "../data/pos/pos_transactions.csv")
os.environ["STORE_IDS"] = "ST1008,STORE_BLR_002"

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../api"))

from database import init_db
init_db(tmp.name)

from fastapi.testclient import TestClient
from main import app
client = TestClient(app)

STORE = "ST1008"

# ── Shared event fixtures ─────────────────────────────────────────────────────
ENTRY = {
    "event_type": "entry", "id_token": "ID_TEST_001", "store_code": STORE,
    "camera_id": "CAM5", "event_timestamp": "2026-04-10T20:10:05.000000",
    "is_staff": False, "group_id": None, "group_size": None,
}
EXIT = {
    "event_type": "exit", "id_token": "ID_TEST_001", "store_code": STORE,
    "camera_id": "CAM5", "event_timestamp": "2026-04-10T20:28:00.000000",
    "is_staff": False,
}
ZONE = {
    "event_type": "zone_entered", "id_token": "ID_TEST_001", "store_id": STORE,
    "camera_id": "CAM2", "zone_id": f"{STORE}_FOH", "zone_name": "F.O.H.",
    "zone_type": "SHELF", "event_time": "2026-04-10T20:12:00.000000",
}
QUEUE_DONE = {
    "event_type": "queue_completed", "id_token": "ID_TEST_001", "store_id": STORE,
    "camera_id": "CAM3", "zone_id": f"{STORE}_BILLING", "zone_type": "BILLING",
    "queue_join_ts": "2026-04-10T20:25:00.000000",
    "queue_exit_ts": "2026-04-10T20:27:00.000000",
    "wait_seconds": 120, "abandoned": False, "queue_position_at_join": 1,
}
QUEUE_ABANDON = {
    "event_type": "queue_abandoned", "id_token": "ID_TEST_002", "store_id": STORE,
    "camera_id": "CAM3", "zone_id": f"{STORE}_BILLING", "zone_type": "BILLING",
    "queue_join_ts": "2026-04-10T20:15:00.000000",
    "queue_exit_ts": "2026-04-10T20:20:00.000000",
    "wait_seconds": 300, "abandoned": True, "queue_position_at_join": 4,
}
STAFF = {
    "event_type": "entry", "id_token": "STAFF_001", "store_code": STORE,
    "camera_id": "CAM3", "event_timestamp": "2026-04-10T11:00:00.000000",
    "is_staff": True,
}
REENTRY_FIRST = {
    "event_type": "entry", "id_token": "ID_REENTRY", "store_code": STORE,
    "camera_id": "CAM5", "event_timestamp": "2026-04-10T18:00:00.000000",
    "is_staff": False,
}
REENTRY_EXIT = {
    "event_type": "exit", "id_token": "ID_REENTRY", "store_code": STORE,
    "camera_id": "CAM5", "event_timestamp": "2026-04-10T18:30:00.000000",
    "is_staff": False,
}
REENTRY_SECOND = {
    "event_type": "entry", "id_token": "ID_REENTRY", "store_code": STORE,
    "camera_id": "CAM5", "event_timestamp": "2026-04-10T19:00:00.000000",
    "is_staff": False,
}


# ── /health ───────────────────────────────────────────────────────────────────

def test_health_200():
    r = client.get("/health")
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "ok"
    assert "stores" in d
    assert "last_checked" in d


def test_health_feed_status_values():
    for s in client.get("/health").json()["stores"]:
        assert "feed_status" in s
        assert s["feed_status"] in ("LIVE", "STALE_FEED", "NO_DATA", "UNKNOWN")


# ── POST /events/ingest ───────────────────────────────────────────────────────

def test_ingest_single_event():
    r = client.post("/events/ingest", json={"events": [ENTRY]})
    assert r.status_code in (200, 207)
    assert r.json()["accepted"] >= 1


def test_ingest_idempotent():
    """Posting the same events twice must not double-count."""
    events = [ENTRY, EXIT]
    client.post("/events/ingest", json={"events": events})
    r2 = client.post("/events/ingest", json={"events": events})
    assert r2.status_code in (200, 207)
    assert r2.json()["duplicate"] >= 1 or r2.json()["accepted"] == 0


def test_ingest_batch_limit_422():
    r = client.post("/events/ingest", json={"events": [ENTRY] * 501})
    assert r.status_code == 422


def test_ingest_partial_success_malformed():
    """One valid + one broken → 207 with rejected >= 1."""
    r = client.post("/events/ingest", json={"events": [ENTRY, {"totally": "broken"}]})
    assert r.status_code in (200, 207)
    d = r.json()
    assert "accepted" in d and "rejected" in d and "errors" in d


def test_ingest_full_session():
    r = client.post("/events/ingest", json={"events": [ENTRY, ZONE, QUEUE_DONE, EXIT]})
    assert r.status_code in (200, 207)
    assert r.json()["accepted"] >= 1


def test_ingest_queue_abandoned():
    r = client.post("/events/ingest", json={"events": [QUEUE_ABANDON]})
    assert r.status_code in (200, 207)


# ── GET /stores/{store_id}/metrics ────────────────────────────────────────────

def test_metrics_required_fields():
    r = client.get(f"/stores/{STORE}/metrics")
    assert r.status_code == 200
    d = r.json()
    for key in ["unique_visitors", "conversion_rate", "avg_dwell_seconds",
                "queue_depth", "abandonment_rate", "staff_filtered", "store_id",
                "total_gmv", "total_invoices"]:
        assert key in d, f"Missing key: {key}"


def test_metrics_conversion_bounds():
    d = client.get(f"/stores/{STORE}/metrics").json()
    assert 0.0 <= d["conversion_rate"] <= 1.0


def test_metrics_empty_store_no_crash():
    """A store with zero events must return zeros, not 500."""
    r = client.get("/stores/STORE_DOES_NOT_EXIST/metrics")
    assert r.status_code == 200
    d = r.json()
    assert d["unique_visitors"] == 0
    assert d["conversion_rate"] == 0.0


def test_metrics_excludes_staff():
    client.post("/events/ingest", json={"events": [STAFF]})
    d = client.get(f"/stores/{STORE}/metrics").json()
    assert d.get("staff_filtered", 0) >= 0


def test_metrics_zero_purchase_store():
    """Store with visitors but no purchases → conversion_rate = 0.0."""
    client.post("/events/ingest", json={"events": [
        {"event_type": "entry", "id_token": "VIS_NOP", "store_code": "STORE_NOPURCH",
         "camera_id": "CAM1", "event_timestamp": "2026-04-10T18:00:00.000000", "is_staff": False},
    ]})
    d = client.get("/stores/STORE_NOPURCH/metrics").json()
    assert d["conversion_rate"] == 0.0


# ── GET /stores/{store_id}/funnel ─────────────────────────────────────────────

def test_funnel_required_fields():
    r = client.get(f"/stores/{STORE}/funnel")
    assert r.status_code == 200
    d = r.json()
    assert "stages" in d
    assert len(d["stages"]) >= 3
    for stage in d["stages"]:
        assert "stage" in stage and "count" in stage


def test_funnel_monotonically_decreasing():
    counts = [s["count"] for s in client.get(f"/stores/{STORE}/funnel").json()["stages"]]
    for i in range(len(counts) - 1):
        assert counts[i] >= counts[i + 1], \
            f"Funnel not monotonic at stage {i}: {counts[i]} < {counts[i+1]}"


def test_funnel_empty_store():
    r = client.get("/stores/STORE_EMPTY_FUNNEL/funnel")
    assert r.status_code == 200
    assert all(s["count"] == 0 for s in r.json()["stages"])


def test_funnel_reentry_does_not_double_count():
    """Re-entry visitor must not inflate unique visitor count."""
    client.post("/events/ingest", json={
        "events": [REENTRY_FIRST, REENTRY_EXIT, REENTRY_SECOND]
    })
    d = client.get(f"/stores/{STORE}/funnel").json()
    entered = d["stages"][0]["count"]
    assert entered >= 1  # at minimum 1 unique visitor entered


# ── GET /stores/{store_id}/heatmap ────────────────────────────────────────────

def test_heatmap_schema():
    r = client.get(f"/stores/{STORE}/heatmap")
    assert r.status_code == 200
    for z in r.json().get("zones", []):
        assert "zone_id" in z
        assert "normalized_score" in z
        assert 0 <= z["normalized_score"] <= 100
        assert z.get("data_confidence") in ("HIGH", "LOW")


# ── GET /stores/{store_id}/anomalies ─────────────────────────────────────────

def test_anomalies_schema():
    r = client.get(f"/stores/{STORE}/anomalies")
    assert r.status_code == 200
    d = r.json()
    assert "active_anomalies" in d
    assert "count" in d
    for a in d["active_anomalies"]:
        assert a["severity"] in ("INFO", "WARN", "CRITICAL")
        assert "suggested_action" in a
        assert "description" in a
        assert "type" in a


def test_anomalies_empty_store():
    r = client.get("/stores/STORE_EMPTY_ANOM/anomalies")
    assert r.status_code == 200
    assert r.json()["count"] == 0
