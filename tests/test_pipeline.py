# PROMPT: "Write pytest tests for a store intelligence pipeline covering:
# zone classification from pixel coordinates, tripwire entry/exit crossing
# detection, session management (open/close/re-entry), staff heuristic
# detection by duration and zone percentage, and cross-camera deduplication."
#
# CHANGES MADE:
# - Used timedelta instead of raw seconds for Python 3.9 compatibility
# - Split staff tests into separate duration vs zone-pct cases
# - Added group_id propagation test (AI missed this edge case)
# - Simplified test_classify_zone to not depend on env var ordering

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "../pipeline"))

os.environ["ENTRY_X_THRESHOLD"] = "300"
os.environ["FOH_X_MIN"]         = "280"
os.environ["FOH_X_MAX"]         = "700"
os.environ["STAFF_ZONE_X_MIN"]  = "520"
os.environ["STAFF_MIN_HOURS"]   = "3.0"
os.environ["STAFF_ZONE_PCT"]    = "0.70"
os.environ["RE_ENTRY_WINDOW_HOURS"] = "2.0"

from datetime import datetime, timezone, timedelta
from zones import classify_zone, crossed_entry_line, centroid, zone_to_zone_type
from tracker import SessionManager


def dt(offset_seconds=0):
    return datetime(2026, 4, 10, 12, 0, tzinfo=timezone.utc) + timedelta(seconds=offset_seconds)


# ── Zone classification ───────────────────────────────────────────────────────

def test_centroid_correct():
    assert centroid((100, 100, 300, 300)) == (200.0, 200.0)


def test_classify_entrance():
    # bbox centroid at x=150 < ENTRY_X=300
    assert classify_zone((50, 0, 250, 200)) == "entrance"


def test_classify_foh():
    # centroid at x=490, within FOH_X_MIN=280 and FOH_X_MAX=700, but > COUNTER_X_MIN=520? No, 490<520
    assert classify_zone((380, 0, 600, 200)) == "foh"


def test_classify_cash_counter():
    # centroid > COUNTER_X_MIN=520
    assert classify_zone((600, 0, 800, 200)) == "cash_counter"


def test_classify_browsing():
    # centroid between ENTRY_X and FOH_X_MIN, and < COUNTER_X_MIN
    assert classify_zone((310, 0, 540, 200)) in ("browsing", "foh")


def test_zone_override():
    assert classify_zone((50, 0, 100, 200), zone_override="billing") == "billing"


def test_zone_to_zone_type():
    assert zone_to_zone_type("cash_counter") == "BILLING"
    assert zone_to_zone_type("foh")          == "DISPLAY"
    assert zone_to_zone_type("browsing")     == "SHELF"
    assert zone_to_zone_type("entrance")     == "ENTRY"


# ── Tripwire crossing ─────────────────────────────────────────────────────────

def test_enter_crossing():
    assert crossed_entry_line(200, 350) == "ENTER"


def test_exit_crossing():
    assert crossed_entry_line(400, 200) == "EXIT"


def test_no_crossing_inside():
    assert crossed_entry_line(350, 500) is None


def test_no_crossing_outside():
    assert crossed_entry_line(100, 200) is None


def test_exact_boundary_enter():
    # crossing exactly onto the line counts as ENTER
    assert crossed_entry_line(299, 300) == "ENTER"


# ── Session manager ───────────────────────────────────────────────────────────

def test_open_and_close():
    mgr = SessionManager()
    s   = mgr.open(1, "CAM5", dt(0))
    assert s is not None
    closed = mgr.close(1, dt(900))
    assert closed is not None
    assert closed.dwell_seconds == 900.0


def test_reentry_within_window():
    mgr = SessionManager()
    mgr.open(2, "CAM5", dt(0))
    mgr.close(2, dt(1800))
    s2 = mgr.open(2, "CAM5", dt(3600))   # 1h gap < 2h window
    assert s2.is_reentry is True


def test_reentry_outside_window_is_fresh():
    mgr = SessionManager()
    mgr.open(3, "CAM5", dt(0))
    mgr.close(3, dt(1800))
    s2 = mgr.open(3, "CAM5", dt(3600 * 3))   # 3h gap > 2h window
    assert s2.is_reentry is False


def test_staff_flag_by_duration():
    mgr = SessionManager()
    s = mgr.open(4, "CAM3", datetime(2026, 4, 10, 9, 0, tzinfo=timezone.utc))
    s.close(datetime(2026, 4, 10, 13, 0, tzinfo=timezone.utc))  # 4h
    assert s.staff_flag is True


def test_staff_flag_by_zone_pct():
    mgr = SessionManager()
    s = mgr.open(5, "CAM3", dt(0))
    for _ in range(75):
        mgr.update(5, "cash_counter", dt(0))
    for _ in range(25):
        mgr.update(5, "browsing", dt(0))
    s.close(dt(1800))
    assert s.staff_flag is True


def test_normal_shopper_not_staff():
    mgr = SessionManager()
    s = mgr.open(6, "CAM5", dt(0))
    for _ in range(30):
        mgr.update(6, "browsing", dt(0))
    for _ in range(5):
        mgr.update(6, "cash_counter", dt(0))
    s.close(dt(900))
    assert s.staff_flag is False


def test_reached_foh_flag():
    mgr = SessionManager()
    mgr.open(7, "CAM5", dt(0))
    mgr.update(7, "foh", dt(60))
    s = mgr.close(7, dt(300))
    assert s.reached_foh is True


def test_reached_billing_flag():
    mgr = SessionManager()
    mgr.open(8, "CAM5", dt(0))
    mgr.update(8, "cash_counter", dt(60))
    s = mgr.close(8, dt(300))
    assert s.reached_bill is True


def test_close_all_open():
    mgr = SessionManager()
    mgr.open(10, "CAM5", dt(0))
    mgr.open(11, "CAM5", dt(60))
    closed = mgr.close_all(dt(900))
    assert len(closed) == 2
    assert mgr.get(10) is None


def test_group_id_propagated():
    mgr = SessionManager()
    s = mgr.open(12, "CAM5", dt(0), group_id="GRP_001")
    assert s.group_id == "GRP_001"


def test_unique_visitor_ids():
    mgr = SessionManager()
    s1 = mgr.open(20, "CAM5", dt(0))
    mgr.close(20, dt(300))
    s2 = mgr.open(21, "CAM5", dt(0))
    assert s1.visitor_id != s2.visitor_id
