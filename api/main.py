from __future__ import annotations
import os, csv, uuid, logging, time, json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import List

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from database import init_db, get_conn, DB_PATH
from ingestion import ingest_events
from metrics import get_store_metrics, get_funnel, get_heatmap, get_anomalies, get_health

# ── Structured JSON logging ───────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format='%(message)s',
)
logger = logging.getLogger("api")

POS_CSV      = os.getenv("POS_CSV",      "/data/pos/pos_transactions.csv")
STORE_LAYOUT = os.getenv("STORE_LAYOUT", "/data/store_layout.json")
STORE_IDS    = os.getenv("STORE_IDS",    "ST1008,STORE_BLR_002").split(",")


# ── Pydantic models ───────────────────────────────────────────────────────────
class IngestRequest(BaseModel):
    events: List[dict] = Field(..., max_length=500)


# ── Startup helpers ───────────────────────────────────────────────────────────
def _load_pos() -> None:
    try:
        conn = get_conn(DB_PATH)
        with open(POS_CSV) as f:
            rows = list(csv.DictReader(f))
        for r in rows:
            date_str = r.get("order_date", "")
            time_str = r.get("order_time", "")
            try:
                if date_str and len(date_str.split("-")[0]) == 2:
                    d = datetime.strptime(f"{date_str} {time_str}", "%d-%m-%Y %H:%M:%S")
                else:
                    d = datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M:%S")
                ts = d.isoformat() + "Z"
            except Exception:
                ts = None
            try:
                conn.execute("""
                    INSERT OR IGNORE INTO pos_transactions
                    (order_id,store_id,order_date,order_time,timestamp_utc,product_id,brand_name,total_amount)
                    VALUES (?,?,?,?,?,?,?,?)
                """, (r.get("order_id"), r.get("store_id"), date_str, time_str, ts,
                      r.get("product_id"), r.get("brand_name"),
                      float(r.get("total_amount", 0) or 0)))
            except Exception:
                pass
        conn.commit()
        conn.close()
        logger.info(json.dumps({"event": "pos_loaded", "rows": len(rows)}))
    except FileNotFoundError:
        logger.warning(json.dumps({"event": "pos_missing", "path": POS_CSV}))
    except Exception as e:
        logger.error(json.dumps({"event": "pos_error", "error": str(e)}))


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(json.dumps({"event": "api_startup"}))
    init_db(DB_PATH)
    _load_pos()
    yield
    logger.info(json.dumps({"event": "api_shutdown"}))


# ── App ───────────────────────────────────────────────────────────────────────
app = FastAPI(
    title="Store Intelligence API",
    description="Purplle Tech Challenge 2026 — Real-time store analytics from CCTV pipeline",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Structured request logging ────────────────────────────────────────────────
@app.middleware("http")
async def log_requests(request: Request, call_next):
    trace_id = str(uuid.uuid4())[:8]
    store_id = request.path_params.get("store_id", "-")
    start    = time.time()
    response = await call_next(request)
    latency  = round((time.time() - start) * 1000, 1)
    logger.info(json.dumps({
        "trace_id":    trace_id,
        "store_id":    store_id,
        "endpoint":    str(request.url.path),
        "method":      request.method,
        "status_code": response.status_code,
        "latency_ms":  latency,
    }))
    response.headers["X-Trace-ID"] = trace_id
    return response


# ── Global error handler — no raw stack traces ────────────────────────────────
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(json.dumps({"event": "unhandled_error", "error": str(exc)}))
    return JSONResponse(
        status_code=500,
        content={"error": "internal_server_error",
                 "message": "An unexpected error occurred. Check logs for details."},
    )


# ── /health ───────────────────────────────────────────────────────────────────
@app.get("/health", summary="Service liveness + per-store feed status")
def health():
    try:
        return get_health(STORE_IDS)
    except Exception:
        return JSONResponse(status_code=503, content={
            "error": "service_unavailable",
            "message": "Database unavailable",
        })


# ── POST /events/ingest ───────────────────────────────────────────────────────
@app.post("/events/ingest",
          summary="Ingest up to 500 events. Idempotent by event_id. Partial success on bad events.")
def ingest(request: IngestRequest):
    if len(request.events) > 500:
        raise HTTPException(status_code=422, detail="Batch size exceeds 500 events")
    result = ingest_events(request.events)
    logger.info(json.dumps({"event": "ingest", "event_count": len(request.events), **result}))
    status = 200 if result["rejected"] == 0 else 207
    return JSONResponse(status_code=status, content=result)


# ── GET /stores/{store_id}/metrics ────────────────────────────────────────────
@app.get("/stores/{store_id}/metrics",
         summary="Real-time KPIs: unique visitors, conversion, dwell, queue depth")
def metrics(store_id: str):
    try:
        return get_store_metrics(store_id)
    except Exception as e:
        logger.error(json.dumps({"event": "metrics_error", "store_id": store_id, "error": str(e)}))
        raise HTTPException(status_code=500, detail=str(e))


# ── GET /stores/{store_id}/funnel ─────────────────────────────────────────────
@app.get("/stores/{store_id}/funnel",
         summary="Session-based conversion funnel. Re-entries do not double-count.")
def funnel(store_id: str):
    try:
        return get_funnel(store_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── GET /stores/{store_id}/heatmap ────────────────────────────────────────────
@app.get("/stores/{store_id}/heatmap",
         summary="Zone visit frequency + avg dwell, normalised 0-100")
def heatmap(store_id: str):
    try:
        return get_heatmap(store_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ── GET /stores/{store_id}/anomalies ─────────────────────────────────────────
@app.get("/stores/{store_id}/anomalies",
         summary="Active anomalies: queue spike, high abandonment, conversion drop, dead zone")
def anomalies(store_id: str):
    try:
        return get_anomalies(store_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
