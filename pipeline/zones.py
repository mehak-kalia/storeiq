from __future__ import annotations
import os

# ── Zone x-pixel boundaries (tunable via env) ─────────────────────────────────
# Derived from store floor plan. Entry/exit door is LEFT side of frame.
# Cash counter (billing) is RIGHT side. F.O.H. is CENTRE.
ENTRY_X       = int(os.getenv("ENTRY_X_THRESHOLD", 300))
FOH_X_MIN     = int(os.getenv("FOH_X_MIN", 280))
FOH_X_MAX     = int(os.getenv("FOH_X_MAX", 700))
COUNTER_X_MIN = int(os.getenv("STAFF_ZONE_X_MIN", 520))


def centroid(bbox) -> tuple:
    x1, y1, x2, y2 = bbox
    return ((x1 + x2) / 2, (y1 + y2) / 2)


def classify_zone(bbox, zone_override: str = None) -> str:
    if zone_override:
        return zone_override
    cx, _ = centroid(bbox)
    if cx < ENTRY_X:
        return "entrance"
    if cx >= COUNTER_X_MIN:
        return "cash_counter"
    if FOH_X_MIN <= cx <= FOH_X_MAX:
        return "foh"
    return "browsing"


def crossed_entry_line(prev_cx: float, curr_cx: float):
    """Returns 'ENTER', 'EXIT', or None."""
    if prev_cx < ENTRY_X <= curr_cx:
        return "ENTER"
    if prev_cx >= ENTRY_X > curr_cx:
        return "EXIT"
    return None


def zone_to_zone_type(zone: str) -> str:
    mapping = {
        "cash_counter": "BILLING",
        "foh":          "DISPLAY",
        "browsing":     "SHELF",
        "entrance":     "ENTRY",
    }
    return mapping.get(zone, "SHELF")


def zone_to_zone_id(zone: str, store_id: str) -> str:
    mapping = {
        "cash_counter": f"{store_id}_BILLING",
        "foh":          f"{store_id}_FOH",
        "browsing":     f"{store_id}_FLOOR",
        "entrance":     f"{store_id}_ENTRY",
    }
    return mapping.get(zone, f"{store_id}_UNKNOWN")
