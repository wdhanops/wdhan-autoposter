from collections import Counter
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from autoposter import performance, schedule, stats

NY = ZoneInfo("America/New_York")


def test_learned_plan_stays_in_window_with_gaps_and_varies():
    seen = set()
    for d in range(1, 29):
        slots = schedule.day_plan(date(2027, 2, d), "tiktok", 3, window_start="08:00",
                                  window_end="23:30", weight=lambda t: 1.0)
        local = sorted(s.when.astimezone(NY) for s in slots)
        assert len(local) == 3
        for t in local:
            assert (8, 0) <= (t.hour, t.minute) <= (23, 30)
        assert all(b - a >= timedelta(minutes=75) for a, b in zip(local, local[1:]))
        seen.update((t.hour, t.minute) for t in local)
    assert len(seen) > 70  # times rarely repeat from day to day


def test_learned_plan_leans_toward_best_hours_but_keeps_testing():
    best = lambda t: 4.0 if 19 <= t.hour < 21 else 0.25
    hours = Counter()
    for d in range(1, 120):
        for s in schedule.day_plan(date(2027, 1, 1) + timedelta(days=d), "instagram", 2,
                                   window_start="08:00", window_end="23:30", weight=best):
            hours[s.when.astimezone(NY).hour in (19, 20)] += 1
    share = hours[True] / sum(hours.values())
    assert 0.35 < share < 0.9  # mostly the winning block, but plenty elsewhere


def test_booked_slots_keep_their_times():
    day = date(2027, 3, 3)
    booked = datetime(2027, 3, 3, 12, 7, tzinfo=NY).astimezone(timezone.utc)
    slots = schedule.day_plan(day, "tiktok", 3, weight=lambda t: 1.0, fixed={"2027-03-03#1": booked})
    by_id = {s.slot_id: s.when for s in slots}
    assert by_id["2027-03-03#1"] == booked
    assert len(slots) == 3
    assert all(abs(w - booked) >= timedelta(minutes=75) for k, w in by_id.items() if k != "2027-03-03#1")


def test_open_slots_never_land_in_the_past():
    now = datetime(2027, 3, 3, 15, 0, tzinfo=NY).astimezone(timezone.utc)
    ups = schedule.upcoming(now, "tiktok", 3, set(), weight=lambda t: 1.0)
    assert ups and all(s.when >= now - timedelta(minutes=5) for s in ups)


def _row(p, hour, views, days_ago, now):
    posted = (now - timedelta(days=days_ago)).astimezone(NY).replace(hour=hour, minute=10)
    return {"platform": p, "posted": posted.strftime("%Y-%m-%dT%H:%M:%S%z"), "views": str(views),
            "hook_id": "H1", "clip_id": "C1", "tags": "", "slot": "x"}


def test_time_model_per_account():
    now = datetime(2027, 3, 20, 12, tzinfo=timezone.utc)
    st = []
    for d in range(2, 20):
        st.append(_row("tiktok", 20, 900, d, now))
        st.append(_row("tiktok", 9, 100, d, now))
        st.append(_row("youtube", 9, 900, d, now))
        st.append(_row("youtube", 20, 100, d, now))
    m = performance.build(st, now)
    eve = datetime(2027, 3, 21, 20, 30, tzinfo=NY)
    morn = datetime(2027, 3, 21, 9, 30, tzinfo=NY)
    assert m.time("tiktok", eve) > 1.5 > 0.7 > m.time("tiktok", morn)
    assert m.time("youtube", morn) > 1.5 > 0.7 > m.time("youtube", eve)
    assert m.time("facebook", eve) == 1.0
    assert m.call("time", ("tiktok", 20)) == "Favored"
    board = stats.scoreboard([dict(r, clip="c", hook="h", song="Lift Off") for r in st], now, m)
    names = [r[1] for r in board if r and r[0] == "Time"]
    assert names[0] == "Clips TikTok, 8 PM to 10 PM"
