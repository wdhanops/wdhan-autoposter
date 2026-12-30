import random
from datetime import datetime, timedelta, timezone

from autoposter import run
from autoposter.picker import Clip, Hook, LogEntry, pick, too_close

NOW = datetime(2026, 12, 24, 15, 0, tzinfo=timezone.utc)


def test_same_scene_counts_as_same_clip():
    scenes = {"a": "yellow", "b": "yellow"}
    log = [LogEntry(NOW - timedelta(hours=2), "tiktok", "a", "h1", "Lift Off")]
    assert too_close("tiktok", "b", "h2", log, NOW, scenes)            # same footage, 2h
    assert not too_close("tiktok", "c", "h2", log, NOW, scenes)
    # On TikTok a scene waits 4 days; elsewhere the usual ~2 days.
    old = [LogEntry(NOW - timedelta(days=3), "tiktok", "a", "h1", "Lift Off")]
    assert too_close("tiktok", "b", "h2", old, NOW, scenes, scene_days=4)
    assert not too_close("tiktok", "b", "h2", old, NOW, scenes, scene_days=0)


def test_pick_skips_scene_twin():
    clips = [Clip("a", "Lift Off", scene="yellow"), Clip("b", "Lift Off", scene="Yellow "),
             Clip("c", "Lift Off")]
    hooks = [Hook(f"h{i}", "x", "Both") for i in range(6)]
    log = [LogEntry(NOW - timedelta(days=1), "tiktok", "a", "h0", "Lift Off")]
    for seed in range(30):
        c, _ = pick("tiktok", clips, hooks, log, now=NOW, rng=random.Random(seed), scene_days=4)
        assert c.clip_id == "c"


def test_scene_days_setting():
    assert run.scene_days({"tiktok_scene_rest_days": "4"}, "tiktok") == 4
    assert run.scene_days({"tiktok_scene_rest_days": "4"}, "instagram") == 0
    assert run.scene_days(None, "tiktok") == 0


def test_no_bunching_late_in_day():
    from autoposter import schedule
    day = datetime(2026, 12, 22).date()
    late = datetime(2026, 12, 23, 3, 30, tzinfo=timezone.utc)  # 10:30 PM ET, 1h left
    slots = schedule.learned_plan(day, "tiktok", 5, "America/New_York", "8:00", "23:30",
                                  lambda t: 1.0, {}, late)
    times = sorted(s.when for s in slots)
    assert all(b - a >= timedelta(minutes=70) for a, b in zip(times, times[1:]))


def test_recheck_booked(monkeypatch):
    def row(p, slot, clip, hook, when, status="scheduled"):
        return {"platform": p, "slot": slot, "clip_id": clip, "hook_id": hook, "song": "Lift Off",
                "status": status, "job_id": "j" + slot + p, "post_when": when, "when": NOW}
    rows = [row("tiktok", "2026-12-23#1", "a", "h1", NOW - timedelta(days=1), "sent"),
            row("tiktok", "2026-12-24#2", "b", "h2", NOW + timedelta(hours=3)),   # scene twin
            row("tiktok", "2026-12-24#3", "c", "h3", NOW + timedelta(hours=6)),   # fine
            row("tiktok", "2026-12-24#5", "d", "h4", NOW + timedelta(hours=9)),   # over 3/day
            row("instagram", "2026-12-24#2", "b", "h2", NOW + timedelta(hours=3)),  # other rules
            row("instagram_story", "2026-12-24#2", "b", "h2", NOW + timedelta(hours=3))]
    clips = [Clip("a", "Lift Off", scene="yellow"), Clip("b", "Lift Off", scene="yellow"),
             Clip("c", "Lift Off"), Clip("d", "Lift Off")]
    got = []
    monkeypatch.setattr(run, "cancel_pending", lambda sheet, rs, now, why="": got.extend(rs))
    s = {"tiktok_posts_per_day": "3", "tiktok_scene_rest_days": "4", "posts_per_day": "3"}
    assert run.recheck_booked(None, s, rows, clips, NOW) == 2
    assert {(r["platform"], r["slot"]) for r in got} == {("tiktok", "2026-12-24#2"),
                                                         ("tiktok", "2026-12-24#5")}


def test_cancelled_posts_dont_count():
    rows = [{"platform": "tiktok", "slot": "s1", "status": "scheduled"},
            {"platform": "tiktok", "slot": "s1", "status": "cancelled"},
            {"platform": "tiktok", "slot": "s2", "status": "sent"}]
    cur = run.current_rows(rows)
    assert sorted((r["slot"], r["status"]) for r in cur) == [("s1", "cancelled"), ("s2", "sent")]


def test_stories_off_cancels_booked(monkeypatch):
    # Guarded in main(); here just check the selection logic matches pending story jobs.
    later = NOW + timedelta(hours=5)
    rows = [{"platform": "instagram_story", "slot": "s1", "status": "scheduled", "job_id": "j1",
             "post_when": later},
            {"platform": "instagram", "slot": "s1", "status": "scheduled", "job_id": "j2",
             "post_when": later}]
    want = set()
    stale = [r for r in run.pending_jobs(rows, NOW)
             if r["platform"].endswith(run.STORY) and r["platform"] not in want]
    assert [r["platform"] for r in stale] == ["instagram_story"]
