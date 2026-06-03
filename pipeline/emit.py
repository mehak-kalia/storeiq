from __future__ import annotations
"""
emit.py — Event schema definition and emission to the Intelligence API.

Every detection produces a structured event matching the schema in the
problem statement. Events are POSTed to POST /events/ingest in batches.
"""

import uuid
import json
import logging
import requests
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger("emit")

API_BASE   = "http://localhost:8000"
BATCH_SIZE = 50   # flush to API every N events
STORE_ID   = "ST1008"


def make_event(
    event_type:  str,
    visitor_id:  str,
    camera_id:   str,
    timestamp:   datetime,
    store_id:    str     = STORE_ID,
    zone_id:     str     = None,
    zone_name:   str     = None,
    zone_type:   str     = None,
    is_staff:    bool    = False,
    confidence:  float   = 0.0,
    group_id:    str     = None,
    group_size:  int     = None,
    dwell_ms:    int     = None,
    queue_depth: int     = None,
    abandoned:   bool    = None,
    wait_seconds:int     = None,
    queue_pos:   int     = None,
    is_reentry:  bool    = False,
) -> dict:
    """Build a structured event dict matching the problem statement schema."""
    evt = {
        "event_id":        str(uuid.uuid4()),
        "store_id":        store_id,
        "store_code":      store_id,
        "camera_id":       camera_id,
        "id_token":        visitor_id,
        "event_type":      event_type,
        "event_timestamp": timestamp.isoformat(),
        "is_staff":        is_staff,
        "confidence":      round(confidence, 3),
        "group_id":        group_id,
        "group_size":      group_size,
    }
    if zone_id:
        evt["zone_id"]   = zone_id
        evt["zone_name"] = zone_name or zone_id
        evt["zone_type"] = zone_type or "SHELF"
        evt["event_time"] = timestamp.isoformat()
    if dwell_ms is not None:
        evt["dwell_ms"] = dwell_ms
    if queue_depth is not None:
        evt["queue_depth"] = queue_depth
    if abandoned is not None:
        evt["abandoned"] = abandoned
        evt["queue_join_ts"]  = timestamp.isoformat()
        evt["queue_exit_ts"]  = timestamp.isoformat()
        evt["wait_seconds"]   = wait_seconds or 0
        evt["queue_position_at_join"] = queue_pos or 1
    return evt


class EventEmitter:
    """Batches events and POSTs them to the Intelligence API."""

    def __init__(self, api_base: str = API_BASE, batch_size: int = BATCH_SIZE):
        self._api_base   = api_base
        self._batch_size = batch_size
        self._buffer: list[dict] = []
        self._total_emitted = 0

    def emit(self, event: dict) -> None:
        self._buffer.append(event)
        if len(self._buffer) >= self._batch_size:
            self.flush()

    def flush(self) -> None:
        if not self._buffer:
            return
        batch = self._buffer[:]
        self._buffer.clear()
        try:
            r = requests.post(
                f"{self._api_base}/events/ingest",
                json={"events": batch},
                timeout=10,
            )
            result = r.json()
            self._total_emitted += result.get("accepted", 0)
            logger.info(
                f"Flushed {len(batch)} events → "
                f"accepted={result.get('accepted')} "
                f"duplicate={result.get('duplicate')} "
                f"rejected={result.get('rejected')}"
            )
        except Exception as e:
            logger.error(f"Failed to flush {len(batch)} events: {e}")
            # Re-queue on failure (once)
            self._buffer = batch + self._buffer

    def close(self) -> int:
        self.flush()
        logger.info(f"EventEmitter closed. Total emitted: {self._total_emitted}")
        return self._total_emitted
