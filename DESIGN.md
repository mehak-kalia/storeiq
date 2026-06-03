# DESIGN.md — Store Intelligence System

## System Overview

This system processes raw CCTV footage from Purplle retail stores and produces real-time business metrics including store conversion rate, funnel analytics, zone heatmaps, and anomaly detection.

The architecture is split into three independent components connected through a structured event stream and a shared SQLite database.

```
CCTV Video Files
       │
       ▼
┌──────────────────────────────────┐
│  Detection Layer (pipeline/)      │
│  YOLOv8n → ByteTrack → zones     │
│  → emit.py → POST /events/ingest │
└──────────────────────────────────┘
       │  HTTP POST (batched events)
       ▼
┌──────────────────────────────────┐
│  Intelligence API (api/)          │
│  FastAPI + SQLite                 │
│  /metrics /funnel /heatmap        │
│  /anomalies /health               │
└──────────────────────────────────┘
       │  reads DB + API calls
       ▼
┌──────────────────────────────────┐
│  Live Dashboard (dashboard/)      │
│  Streamlit dark UI               │
└──────────────────────────────────┘
```

---

## Component Design

### 1. Detection Layer

**Files:** `pipeline/detect.py`, `pipeline/tracker.py`, `pipeline/zones.py`, `pipeline/emit.py`

**Processing flow:**
```
Frame reader (cv2.VideoCapture)
  → Frame sampler (every FRAME_SKIP=5 frames, effective ~6fps at 30fps source)
  → YOLOv8n detection (class 0=person, conf > 0.40)
  → ByteTrack multi-object tracker (persistent track_id)
  → Zone classifier (pixel-band heuristic from floor plan)
  → Tripwire crossing detector (centroid direction vs ENTRY_X line)
  → SessionManager (open/close/re-entry/staff heuristic)
  → EventEmitter (batch → POST /events/ingest)
```

**Zone geometry:**
Zones are defined as horizontal pixel bands derived from the store floor plan image. The entry/exit tripwire is placed at `x = ENTRY_X` (default 300px), calibrated from the CAM5 footage showing the glass entrance. The cash counter zone is `x > 520px`. F.O.H. is `280px ≤ x ≤ 700px`. All thresholds are environment-variable configurable.

**Session model:**
A session opens on ENTRY and closes on EXIT (or end-of-video). Re-entry is detected when the same `track_id` appears after a closed session within `RE_ENTRY_WINDOW_HOURS=2.0`. Staff are flagged by heuristic: duration ≥ 3 hours OR ≥ 70% of tracked frames in the cash counter zone.

### 2. Event Schema

Events are structured JSON objects matching the `sample_events.jsonl` schema provided with the challenge:

- **entry/exit** events: `id_token`, `store_code`, `camera_id`, `event_timestamp`, `is_staff`, `group_id`
- **zone_entered/zone_exited** events: `zone_id`, `zone_name`, `zone_type`, `event_time`, `zone_hotspot_x/y`
- **zone_dwell** events: emitted every 30 seconds of continuous zone presence, `dwell_ms` field
- **queue_completed/queue_abandoned** events: `queue_join_ts`, `queue_exit_ts`, `wait_seconds`, `abandoned`

All events include `event_id` (UUID v4) for idempotent ingest.

### 3. Intelligence API

**Files:** `api/main.py`, `api/metrics.py`, `api/ingestion.py`, `api/database.py`

**Key design decisions:**

- **Offline-first:** The pipeline runs to completion over video files, then the API serves results. This simplifies the architecture — no Kafka/Flink/Redis needed at this scale. For a live 40-store deployment, the first thing that breaks is SQLite write concurrency; the upgrade path is PostgreSQL + Redis.

- **Idempotent ingest:** `event_id` is a deterministic UUID5 derived from `event_type + visitor_id + timestamp`. Submitting the same event twice produces a UNIQUE constraint violation, caught as `duplicate` not `rejected`.

- **Session tracking in the API layer:** The ingestion layer maintains a `sessions` table alongside `raw_events`, updating it on every `entry`/`exit`/`zone`/`queue` event. This avoids expensive full-table scans at query time.

- **Graceful degradation:** All 5 endpoints catch `Exception` and return structured error responses. The `/health` endpoint returns HTTP 503 with a JSON body if the database is unavailable — no raw stack traces.

### 4. Conversion Rate

```
conversion_rate = sessions_with_purchase / unique_visitors
```

- Sessions (not raw track_ids) are the unit — one visit = one session
- Re-entry visitors open a new session but are the same unique visitor
- Staff sessions excluded via `is_staff=1` flag
- `queue_completed` events mark a session as `purchased=1`

---

## AI-Assisted Decisions

### 1. Frame sampling strategy

**AI suggestion (Claude):** Sample every 3rd frame for better detection accuracy on fast-moving groups.

**My decision:** Sample every 5th frame (default). At 30fps, 5fps effective rate gives 200ms between samples. A person walking at 1.2 m/s moves ~24cm between samples — well within ByteTrack's IoU re-association range. The 3-frame suggestion would increase processing time by 67% with no meaningful improvement in entry count accuracy. Documented in CHOICES.md.

### 2. Staff detection approach

**AI suggestion (Claude):** Use a uniform-colour classifier trained on Purplle staff uniform colours (purple/black).

**My decision:** Zone + duration heuristic instead. The problem spec states faces are blurred and store branding is masked — which also removes most colour-based uniform signals. A heuristic (>3h duration OR >70% time in cash counter) is transparent, tunable, and requires no training data. The POS data confirms 5 active salespersons on April 10 — this provides a direct validation signal.

### 3. Re-ID strategy

**AI suggestion (GPT-4):** Use OSNet/torchreid for appearance-based Re-ID across cameras.

**My decision:** Trajectory-based Re-ID only (session temporal matching). The problem states full-face blur is applied, which significantly degrades appearance embedding quality. Trajectory + temporal heuristics are more reliable under blurred conditions, faster at inference, and don't require a second model download. Limitation: if two different people enter from the same direction within seconds, they may be mis-associated — this is documented as a known limitation.

---

## Known Limitations

1. **Camera calibration:** Zone pixel boundaries are estimates from the floor plan. Production deployment requires homography calibration with physical measurements.

2. **Multi-camera deduplication:** The pipeline uses temporal suppression (30-second window). A person seen by both the entry and FOH camera within 30 seconds counts once. If two different people enter simultaneously, one may be suppressed.

3. **Offline batch only:** The pipeline processes pre-recorded footage. For Part E (live dashboard), events are replayed in real-time by setting `API_BASE` to a running API instance.

4. **SQLite concurrency:** One writer at a time. For 40+ live stores, replace with PostgreSQL + connection pooling.
