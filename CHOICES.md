# CHOICES.md — Engineering Decisions

Three major decisions, each with options considered, what AI suggested, and what I chose and why.

---

## Decision 1: Detection Model — YOLOv8n

### Options considered

| Model | Speed (CPU) | mAP | Rationale |
|---|---|---|---|
| YOLOv8n | ~6fps effective | ~37 | Fast, pretrained COCO person class, auto-downloads |
| YOLOv8m | ~2fps effective | ~50 | Better accuracy, 3× slower on CPU — unacceptable for batch pipeline |
| RT-DETR | ~1fps effective | ~54 | State-of-art accuracy, too slow without GPU |
| MediaPipe BlazePose | ~15fps | lower | Fast but designed for single-person, poor group handling |
| Background subtraction (MOG2) | ~30fps | poor | No bounding boxes, fails with changing lighting |

### What AI suggested (Claude)

"Use YOLOv8m or YOLOv8l for better detection accuracy, especially for groups and partial occlusion."

### What I chose and why

**YOLOv8n.** The business problem requires *counts*, not pixel segmentation. At confidence threshold 0.40, YOLOv8n achieves acceptable recall on upright human figures in retail environments. The 3× speed advantage over YOLOv8m means a 2-hour video clip processes in ~25 minutes on a MacBook CPU rather than ~75 minutes. For a hackathon with a deadline, processing time is a hard constraint. I agreed with the accuracy concern but overrode the model choice on speed grounds.

**On the partial occlusion critique:** ByteTrack's second-pass low-confidence association handles most occlusion cases without requiring a heavier detector. When a person disappears behind a shelf, the Kalman filter maintains trajectory prediction for up to 30 frames (1 second at 30fps effective).

**For staff detection specifically:** I chose a zone + duration heuristic over a VLM (GPT-4V) for zone classification. The faces and store branding are blurred per the problem spec, removing the most reliable visual signals for staff identification. The heuristic (>3h duration OR >70% in cash counter zone) is transparent and directly validatable against the POS data which confirms 5 active salespersons.

---

## Decision 2: Event Schema Design

### Options considered

1. **Strict typed schema (Pydantic models):** Rejects malformed events, clean validation
2. **Flexible dict-based schema:** Accepts any JSON, normalises on ingest
3. **Mirror the sample_events.jsonl exactly:** Copy the provided schema verbatim

### What AI suggested (Claude)

"Define strict Pydantic models for each event type (EntryEvent, ZoneEvent, QueueEvent) and validate on ingest — reject malformed events with a structured error."

### What I chose and why

**Flexible dict-based ingestion with normalisation.** The problem statement explicitly requires "partial success on malformed events" (207 response). Strict Pydantic models would reject the entire batch if one event has an unexpected field. The `sample_events.jsonl` shows two different schemas for entry events (`id_token` + `store_code`) and zone events (`track_id` + `store_id`) — neither is consistent enough for a strict model.

I disagreed with the AI suggestion here. A flexible ingester that normalises inconsistent fields and tracks rejected/accepted/duplicate counts separately is more production-realistic than a strict schema that breaks on any field mismatch.

**Schema normalisation logic:**
- `id_token` OR `track_id` → `visitor_id` (e.g. `VIS_000101`)
- `store_code` OR `store_id` → `store_id`
- `event_timestamp` OR `event_time` OR `queue_join_ts` → `timestamp_utc`
- `event_id` is deterministic UUID5(event_type + visitor_id + timestamp) — enables idempotency

**Zone dwell events:** Emitted every 30 seconds of continuous zone presence (per problem spec). Implemented via `zone_since` dict tracking when a track_id entered its current zone, and `last_dwell` dict tracking when the last ZONE_DWELL was emitted.

---

## Decision 3: API Architecture — SQLite over PostgreSQL

### Options considered

| Storage | Pros | Cons |
|---|---|---|
| SQLite | Zero-infra, single file, `docker compose up` works immediately | No concurrent writes, max ~1000 writes/sec |
| PostgreSQL | Production-grade, concurrent, scales to 40 stores | Requires 4th container, connection pooling, more complex docker-compose |
| Redis | Sub-millisecond reads, natural for live metrics | Data must be persisted separately, operational overhead |
| DuckDB | Excellent analytics queries, columnar | Write patterns don't fit, less familiar ecosystem |

### What AI suggested (Claude)

"Use PostgreSQL with Redis for the live metrics cache — this is the production-realistic choice."

### What I chose and why

**SQLite with WAL mode enabled.** The problem states the API must run via `docker compose up` with no manual steps beyond `git clone`. Adding a PostgreSQL container increases setup complexity, requires credential management, and adds a failure mode (postgres container not ready when API starts). For a single-store single-day submission, SQLite with WAL mode handles the write throughput comfortably (the detection pipeline writes ~50 events/second at most).

I agreed with the PostgreSQL suggestion for production but overrode it for the submission context. The upgrade path is documented in DESIGN.md: swap `sqlite3.connect()` for `psycopg2` connection pool, add a `postgres` service to docker-compose, and update the schema (UUIDs instead of TEXT for primary keys).

**The follow-up question this choice invites:** "At 40 live stores sending events in real time, what is the first thing that breaks?" Answer: SQLite concurrent writes — only one writer at a time. The API would need PostgreSQL + a write queue or direct partition-per-store strategy.

**WAL mode rationale:** `PRAGMA journal_mode=WAL` allows concurrent readers while the writer is active. This means the dashboard can read while the pipeline is writing — a real-world requirement.
