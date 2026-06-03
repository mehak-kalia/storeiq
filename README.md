# Store Intelligence System
**Purplle Tech Challenge 2026 · Round 2**

End-to-end pipeline from raw CCTV footage to live store analytics API and dashboard.

---

## Quick Start — 5 commands

```bash
# 1. Clone
git clone https://github.com/mehak-kalia/storeiq.git && cd storeiq

# 2. Place your video files
cp /path/to/CCTV/*.mp4 data/video/

# 3. Start the API and dashboard
docker compose up --build

# 4. Run the detection pipeline (in a new terminal)
cd pipeline && pip install -r requirements.txt
VIDEO_DIR=../data/video API_BASE=http://localhost:8000 python run_pipeline.py

# 5. Verify
curl http://localhost:8000/stores/ST1008/metrics
```

Dashboard: http://localhost:8501  
API docs:  http://localhost:8000/docs

---

## Architecture

```
CCTV Video
  └── pipeline/detect.py       YOLOv8n + ByteTrack + zone logic
        └── pipeline/emit.py   Structured events → POST /events/ingest
              └── api/main.py  FastAPI — 5 endpoints + health
                    └── dashboard/app.py  Streamlit live UI
```

**Detection model:** YOLOv8n — fast CPU inference (~6fps effective at 30fps source with FRAME_SKIP=5). Chosen over larger variants because the business problem requires counts, not pixel-perfect segmentation, and CPU speed matters for a portable submission.

**Tracker:** ByteTrack — handles occlusion via low-confidence second pass. No appearance re-ID model required.

**Storage:** SQLite — zero-infra, sufficient for single-store single-day, queryable in Python. Documented in CHOICES.md.

---

## Data placement

```
data/
├── video/                    ← place CCTV .mp4 files here
│   ├── CAM5.mp4              (entry/exit camera — most important)
│   ├── CAM1.mp4
│   ├── CAM2.mp4
│   ├── CAM3.mp4
│   └── CAM4.mp4
├── pos/
│   └── pos_transactions.csv  ← place POS CSV here
├── store_layout.json         ← zone definitions (provided)
└── sample_events.jsonl       ← example events for validation
```

---

## Camera configuration

After running `inspect_cameras.py`, edit `data/camera_inspection/camera_config.json`:

```json
{
  "cameras": [
    { "camera_id": "CAM5", "role": "entrance", "entry_x": 300, "count_visits": true },
    { "camera_id": "CAM1", "role": "foh",      "count_visits": false, "zone_override": "foh" },
    { "camera_id": "CAM3", "role": "billing",  "count_visits": false, "zone_override": "cash_counter" }
  ]
}
```

Set `count_visits: true` **only** on the camera covering the entrance door.

---

## API Endpoints

| Endpoint | Description |
|---|---|
| `GET /health` | Service status + per-store feed status (STALE_FEED if >10min lag) |
| `POST /events/ingest` | Ingest up to 500 events. Idempotent by event_id. |
| `GET /stores/{id}/metrics` | Unique visitors, conversion rate, dwell, queue depth |
| `GET /stores/{id}/funnel` | Session-based Entry → Floor → Billing → Purchase funnel |
| `GET /stores/{id}/heatmap` | Zone visit frequency normalised 0–100 |
| `GET /stores/{id}/anomalies` | Queue spike, high abandonment, conversion drop, dead zone |

**Store IDs in this submission:** `ST1008`, `STORE_BLR_002`

---

## Running tests

```bash
cd storeiq
pip install pytest fastapi httpx pydantic pandas
pytest tests/ -v
```

Expected: 30+ tests passing.

---

## Running the pipeline locally (without Docker)

```bash
cd pipeline
pip install -r requirements.txt

# First, inspect cameras to auto-detect roles
VIDEO_DIR=../data/video python inspect_cameras.py

# Then run detection
VIDEO_DIR=../data/video \
API_BASE=http://localhost:8000 \
STORE_ID=ST1008 \
python run_pipeline.py
```

---

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `VIDEO_DIR` | `/data/video` | Directory with CCTV files |
| `API_BASE` | `http://localhost:8000` | Intelligence API base URL |
| `STORE_ID` | `ST1008` | Store identifier |
| `VIDEO_START` | `2026-04-10T20:10:00` | Wall-clock start of video |
| `FRAME_SKIP` | `5` | Process every Nth frame |
| `CONF_THRESHOLD` | `0.40` | YOLO detection confidence minimum |
| `STAFF_MIN_HOURS` | `3.0` | Hours before flagging as staff |
| `STAFF_ZONE_PCT` | `0.70` | Cash counter time % for staff flag |
| `RE_ENTRY_WINDOW_HOURS` | `2.0` | Gap before re-entry counts as new visitor |
| `DB_PATH` | `/data/events.db` | SQLite database path |
| `POS_CSV` | `/data/pos/pos_transactions.csv` | POS transactions CSV |

---

## Dashboard

Live dashboard runs at **http://localhost:8501** and shows:
- Conversion rate, total footfall, GMV, queue depth, avg dwell
- Session-based conversion funnel
- Zone heatmap (visit frequency + dwell)
- Salesperson performance
- Live anomaly log
- Top brands by GMV

The dashboard reads directly from SQLite and the API — it updates on refresh.

---

## DESIGN.md · CHOICES.md

See `DESIGN.md` for system architecture and AI-assisted decisions.  
See `CHOICES.md` for detection model selection, event schema design, and API architecture rationale.
# storeiq
