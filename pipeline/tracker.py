from __future__ import annotations
"""
tracker.py — Session management and visitor Re-ID.

Re-ID approach: trajectory-based. Each track_id gets a unique visitor_id
at session open. Re-entry detection: if a track_id is seen again after
EXIT within RE_ENTRY_WINDOW_HOURS, we emit REENTRY instead of a fresh ENTRY.

Why not appearance-based Re-ID (OSNet, torchreid)?
  The footage has full-face blur (per problem spec), which degrades appearance
  embeddings significantly. Trajectory + temporal heuristics are more reliable
  under these conditions and are transparent/debuggable.

Documented in CHOICES.md decision 2.
"""

import os, uuid, logging
from datetime import datetime, timezone, timedelta
from collections import defaultdict

logger = logging.getLogger("tracker")

STAFF_MIN_HOURS   = float(os.getenv("STAFF_MIN_HOURS",  3.0))
STAFF_ZONE_PCT    = float(os.getenv("STAFF_ZONE_PCT",   0.70))
RE_ENTRY_WINDOW_H = float(os.getenv("RE_ENTRY_WINDOW_HOURS", 2.0))


class VisitorSession:
    def __init__(self, track_id: int, camera_id: str, enter_time: datetime,
                 is_reentry: bool = False, group_id: str = None):
        self.session_id   = str(uuid.uuid4())
        self.visitor_id   = f"VIS_{str(uuid.uuid4())[:6]}"
        self.track_id     = track_id
        self.camera_id    = camera_id
        self.enter_time   = enter_time
        self.exit_time    = None
        self.is_reentry   = is_reentry
        self.group_id     = group_id
        self.staff_flag   = False
        self.reached_foh  = False
        self.reached_bill = False

        # For staff heuristic
        self._frames        = 0
        self._staff_frames  = 0
        self._zone_history: list[str] = []
        self._dwell_start: dict[str, datetime] = {}

    @property
    def dwell_seconds(self):
        if self.exit_time:
            return (self.exit_time - self.enter_time).total_seconds()
        return None

    def update(self, zone: str, now: datetime) -> None:
        self._frames += 1
        self._zone_history.append(zone)
        if zone == "cash_counter":
            self._staff_frames += 1
        if zone in ("foh", "browsing"):
            self.reached_foh = True
        if zone == "cash_counter":
            self.reached_bill = True
        # Staff check every 300 frames
        if self._frames % 300 == 0:
            self._check_staff(now)

    def _check_staff(self, now: datetime) -> None:
        dur_h = (now - self.enter_time).total_seconds() / 3600
        if dur_h >= STAFF_MIN_HOURS:
            self.staff_flag = True
            return
        if self._frames > 0 and (self._staff_frames / self._frames) >= STAFF_ZONE_PCT:
            self.staff_flag = True

    def close(self, exit_time: datetime) -> None:
        self.exit_time = exit_time
        self._check_staff(exit_time)


class SessionManager:
    def __init__(self):
        self._open:   dict[int, VisitorSession]       = {}
        self._closed: dict[int, list[VisitorSession]] = defaultdict(list)

    def open(self, track_id: int, camera_id: str, enter_time: datetime,
             group_id: str = None) -> VisitorSession:
        is_reentry = False
        if track_id in self._closed:
            last = self._closed[track_id][-1]
            if last.exit_time:
                gap_h = (enter_time - last.exit_time).total_seconds() / 3600
                if gap_h <= RE_ENTRY_WINDOW_H:
                    is_reentry = True

        session = VisitorSession(track_id, camera_id, enter_time, is_reentry, group_id)
        self._open[track_id] = session
        logger.info(f"OPEN  track={track_id} visitor={session.visitor_id} reentry={is_reentry}")
        return session

    def get(self, track_id: int):
        return self._open.get(track_id)

    def close(self, track_id: int, exit_time: datetime):
        session = self._open.pop(track_id, None)
        if not session:
            return None
        session.close(exit_time)
        self._closed[track_id].append(session)
        logger.info(
            f"CLOSE track={track_id} visitor={session.visitor_id} "
            f"dwell={session.dwell_seconds:.0f}s staff={session.staff_flag}"
        )
        return session

    def close_all(self, now: datetime) -> list[VisitorSession]:
        closed = []
        for tid in list(self._open.keys()):
            s = self.close(tid, now)
            if s:
                closed.append(s)
        return closed

    def update(self, track_id: int, zone: str, now: datetime) -> None:
        s = self._open.get(track_id)
        if s:
            s.update(zone, now)
