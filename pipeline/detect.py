from __future__ import annotations
"""
detect.py — Main CCTV detection and tracking script.

Flow per frame:
  1. Sample every FRAME_SKIP frames (default 5 → effective ~6fps at 30fps source)
  2. YOLOv8n detects people (class 0, conf > CONF_THRESHOLD)
  3. ByteTrack assigns persistent track_ids
  4. Zone classifier labels each detection
  5. Tripwire crossing → ENTRY / EXIT events
  6. Zone transitions → zone_entered / zone_exited events
  7. 30s continuous dwell → zone_dwell event (per problem spec)
  8. All events batched and POSTed to Intelligence API via EventEmitter

Edge cases handled:
  - Staff: detected by duration (>3h) or >70% frames in cash_counter zone
  - Re-entry: temporal gap < 2h → flagged as re-entry, not new visitor
  - Groups: ByteTrack assigns separate track_ids to individuals in a group
  - Occlusion: ByteTrack Kalman filter maintains trajectory through blind frames
  - Empty periods: pipeline runs normally, emits zero events — API handles gracefully
"""

import os, cv2, logging
from datetime import datetime, timezone, timedelta
from pathlib import Path

from ultralytics import YOLO
import supervision as sv

from zones import centroid, classify_zone, crossed_entry_line, zone_to_zone_type, zone_to_zone_id
from tracker import SessionManager
from emit import EventEmitter, make_event

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s  %(message)s")
logger = logging.getLogger("detect")

FRAME_SKIP       = int(os.getenv("FRAME_SKIP", 5))
CONF_THRESHOLD   = float(os.getenv("CONF_THRESHOLD", 0.40))
API_BASE         = os.getenv("API_BASE", "http://localhost:8000")
STORE_ID         = os.getenv("STORE_ID", "ST1008")
VIDEO_START      = os.getenv("VIDEO_START", "2026-04-10T20:10:00")
DWELL_EMIT_SEC   = int(os.getenv("DWELL_EMIT_SEC", 30))


def ts_from_frame(fps: float, frame_num: int) -> datetime:
    base    = datetime.strptime(VIDEO_START, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    seconds = frame_num / fps
    return base + timedelta(seconds=seconds)


def process_video(video_path: str, camera_id: str, zone_override: str = None,
                  count_visits: bool = True) -> dict:
    logger.info(f"Processing {video_path} cam={camera_id} count_visits={count_visits}")

    model   = YOLO("yolov8n.pt")
    tracker = sv.ByteTrack(
        track_activation_threshold=0.25,
        lost_track_buffer=30,
        minimum_matching_threshold=0.8,
        frame_rate=25,
    )
    session_mgr = SessionManager()
    emitter     = EventEmitter(api_base=API_BASE)

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open: {video_path}")

    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    fps          = cap.get(cv2.CAP_PROP_FPS) or 25.0
    logger.info(f"  {total_frames} frames @ {fps:.1f}fps")

    # Per-track state
    prev_cx:     dict[int, float]    = {}
    prev_zone:   dict[int, str]      = {}
    zone_since:  dict[int, datetime] = {}   # when did track enter current zone
    last_dwell:  dict[int, datetime] = {}   # last ZONE_DWELL emitted

    frame_num = 0
    processed = 0

    while True:
        ret, frame = cap.read()
        if not ret:
            break
        frame_num += 1
        if frame_num % FRAME_SKIP != 0:
            continue
        processed += 1

        now = ts_from_frame(fps, frame_num)

        results    = model(frame, verbose=False, classes=[0], conf=CONF_THRESHOLD)[0]
        detections = sv.Detections.from_ultralytics(results)
        detections = tracker.update_with_detections(detections)

        for i, track_id in enumerate(detections.tracker_id):
            if track_id is None:
                continue
            track_id = int(track_id)
            bbox     = tuple(detections.xyxy[i])
            conf     = float(detections.confidence[i]) if detections.confidence is not None else 0.0
            zone     = classify_zone(bbox, zone_override)
            cx, _    = centroid(bbox)

            session_mgr.update(track_id, zone, now)
            session = session_mgr.get(track_id)

            # ── Entry / Exit tripwire ─────────────────────────────────────
            if count_visits and track_id in prev_cx:
                crossing = crossed_entry_line(prev_cx[track_id], cx)

                if crossing == "ENTER":
                    s = session_mgr.open(track_id, camera_id, now)
                    etype = "reentry" if s.is_reentry else "entry"
                    emitter.emit(make_event(
                        event_type=etype, visitor_id=s.visitor_id,
                        camera_id=camera_id, timestamp=now,
                        store_id=STORE_ID, is_staff=s.staff_flag,
                        confidence=conf, group_id=s.group_id,
                    ))
                    logger.info(f"  {etype.upper()} track={track_id} visitor={s.visitor_id}")

                elif crossing == "EXIT":
                    s = session_mgr.close(track_id, now)
                    if s:
                        emitter.emit(make_event(
                            event_type="exit", visitor_id=s.visitor_id,
                            camera_id=camera_id, timestamp=now,
                            store_id=STORE_ID, is_staff=s.staff_flag,
                            confidence=conf,
                        ))
                        logger.info(f"  EXIT track={track_id} dwell={s.dwell_seconds:.0f}s staff={s.staff_flag}")

            # ── Zone transitions ──────────────────────────────────────────
            if session and track_id in prev_zone and prev_zone[track_id] != zone:
                old_zone = prev_zone[track_id]
                # zone_exited for old zone
                emitter.emit(make_event(
                    event_type="zone_exited", visitor_id=session.visitor_id,
                    camera_id=camera_id, timestamp=now, store_id=STORE_ID,
                    zone_id=zone_to_zone_id(old_zone, STORE_ID),
                    zone_name=old_zone.replace("_", " ").title(),
                    zone_type=zone_to_zone_type(old_zone),
                    is_staff=session.staff_flag, confidence=conf,
                ))
                # zone_entered for new zone
                emitter.emit(make_event(
                    event_type="zone_entered", visitor_id=session.visitor_id,
                    camera_id=camera_id, timestamp=now, store_id=STORE_ID,
                    zone_id=zone_to_zone_id(zone, STORE_ID),
                    zone_name=zone.replace("_", " ").title(),
                    zone_type=zone_to_zone_type(zone),
                    is_staff=session.staff_flag, confidence=conf,
                ))
                zone_since[track_id] = now

            # ── Zone dwell (emit every 30s of continuous dwell) ───────────
            if session and track_id in zone_since:
                dwell_so_far = (now - zone_since[track_id]).total_seconds()
                last_d       = last_dwell.get(track_id)
                since_last   = (now - last_d).total_seconds() if last_d else dwell_so_far
                if dwell_so_far >= DWELL_EMIT_SEC and since_last >= DWELL_EMIT_SEC:
                    emitter.emit(make_event(
                        event_type="zone_dwell", visitor_id=session.visitor_id,
                        camera_id=camera_id, timestamp=now, store_id=STORE_ID,
                        zone_id=zone_to_zone_id(zone, STORE_ID),
                        zone_name=zone.replace("_"," ").title(),
                        zone_type=zone_to_zone_type(zone),
                        dwell_ms=int(dwell_so_far * 1000),
                        is_staff=session.staff_flag, confidence=conf,
                    ))
                    last_dwell[track_id] = now

            prev_cx[track_id]   = cx
            prev_zone[track_id] = zone
            if track_id not in zone_since:
                zone_since[track_id] = now

        if processed % 200 == 0:
            pct = 100 * frame_num // total_frames
            logger.info(f"  [{camera_id}] {frame_num}/{total_frames} ({pct}%)")

    cap.release()

    # Close dangling sessions
    final_ts = ts_from_frame(fps, total_frames)
    for s in session_mgr.close_all(final_ts):
        emitter.emit(make_event(
            event_type="exit", visitor_id=s.visitor_id,
            camera_id=camera_id, timestamp=final_ts,
            store_id=STORE_ID, is_staff=s.staff_flag, confidence=0.0,
        ))

    total = emitter.close()
    logger.info(f"Done [{camera_id}]: processed={processed} emitted={total}")
    return {"camera_id": camera_id, "processed_frames": processed, "events_emitted": total}
