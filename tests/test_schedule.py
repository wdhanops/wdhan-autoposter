from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from autoposter import schedule

NY = ZoneInfo("America/New_York")


def test_slots_inside_window_and_spread():
    for d in range(1, 29):
        slots = schedule.day_plan(date(2027, 2, d), "tiktok", 3)
        local = [s.when.astimezone(NY) for s in slots]
        assert len(local) == 3
        for t in local:
            assert 10 <= t.hour < 22
        gaps = [(b - a) for a, b in zip(local, local[1:])]
        assert all(g >= timedelta(hours=1) for g in gaps)


def test_times_shift_between_days_and_platforms():
    a = schedule.day_plan(date(2027, 2, 1), "tiktok", 3)
    b = schedule.day_plan(date(2027, 2, 2), "tiktok", 3)
    c = schedule.day_plan(date(2027, 2, 1), "youtube", 3)
    ta = [s.when.astimezone(NY).time() for s in a]
    assert ta != [s.when.astimezone(NY).time() for s in b]
    assert ta != [s.when.astimezone(NY).time() for s in c]


def test_due_once_then_done():
    slots = schedule.day_plan(date(2027, 2, 1), "instagram", 3)
    first = slots[0]
    now = first.when + timedelta(minutes=10)
    s = schedule.due_slot(now, "instagram", 3, set())
    assert s and s.slot_id == first.slot_id
    assert schedule.due_slot(now, "instagram", 3, {first.slot_id}) is None


def test_missed_slot_is_skipped_not_burst():
    slots = schedule.day_plan(date(2027, 2, 1), "instagram", 3)
    late = slots[0].when + timedelta(hours=3)
    s = schedule.due_slot(late, "instagram", 3, set())
    assert s is None or s.slot_id != slots[0].slot_id


def test_ramp_up_to_ten():
    slots = schedule.day_plan(date(2027, 2, 1), "tiktok", 10)
    assert len(slots) == 10
    assert len(schedule.day_plan(date(2027, 2, 1), "tiktok", 40)) == 10


def test_upcoming_covers_the_next_two_days():
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz
    from autoposter import schedule as S
    now = _dt(2026, 12, 14, 9, 0, tzinfo=_tz.utc)   # 4 AM in New York
    slots = S.upcoming(now, "instagram", 3, set())
    assert slots == sorted(slots, key=lambda s: s.when)
    assert all(now - _td(hours=2) <= s.when <= now + _td(hours=48) for s in slots)
    days = {s.slot_id.split("#")[0] for s in slots}
    assert {"2026-12-14", "2026-12-15"} <= days
    handled = {s.slot_id for s in slots}
    assert S.upcoming(now, "instagram", 3, handled) == []
