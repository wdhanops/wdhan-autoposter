import random
from datetime import datetime, timedelta, timezone

from autoposter import run
from autoposter.picker import (Clip, Hook, LogEntry, favor_weights, parse_favor, pick,
                               too_close)

NOW = datetime(2026, 12, 21, 17, 0, tzinfo=timezone.utc)


def test_guard_never_relaxes():
    clips = [Clip("c1", "Lift Off")]
    hooks = [Hook("h1", "a", "Both")]
    # Only one pair exists; it ran here 3 days ago, so it waits out the 14 days.
    log = [LogEntry(NOW - timedelta(days=3), "instagram_trial", "c1", "h1", "Lift Off")]
    assert pick("instagram_trial", clips, hooks, log, now=NOW, rng=random.Random(1)) is None
    # Another account is fine.
    assert pick("instagram", clips, hooks, log, now=NOW, rng=random.Random(1)) is not None


def test_same_clip_new_hook_waits():
    log = [LogEntry(NOW - timedelta(hours=10), "instagram_trial", "c1", "h1", "Lift Off")]
    assert too_close("instagram_trial", "c1", "h2", log, NOW)       # same clip, 10h ago
    assert not too_close("instagram_trial", "c1", "h2", log, NOW + timedelta(hours=40))
    assert too_close("instagram_trial", "c2", "h1", log, NOW)       # same hook, 10h ago
    assert not too_close("instagram_trial", "c2", "h3", log, NOW)
    # A booked post later on counts too.
    later = [LogEntry(NOW + timedelta(hours=5), "instagram_trial", "c1", "h1", "Lift Off")]
    assert too_close("instagram_trial", "c1", "h9", later, NOW)


def test_favor():
    clips = [Clip("a", "Lift Off", name="HANDHELD JAIL SECOND VERSE.mp4"),
             Clip("b", "Lift Off", name="YELLOW ROOM.mp4")]
    w = favor_weights(clips, parse_favor("handheld jail x3"))
    assert w == {"a": 3.0}
    hooks = [Hook(f"h{i}", "x", "Both") for i in range(20)]
    rng = random.Random(4)
    n = sum(pick("instagram_trial", clips, hooks, [], now=NOW, rng=rng, favor=w)[0].clip_id == "a"
            for _ in range(400))
    assert 260 < n < 340  # about 3 in 4


class FakeSheet:
    def __init__(self, rows):
        self._rows = rows

    def rows(self, name):
        return self._rows


def stat_row(platform, clip, hook, views, hours_ago):
    d = {c: "" for c in run.stats.STATS_COLS}
    d.update(posted=(NOW - timedelta(hours=hours_ago)).isoformat(), platform=platform,
             clip_id=clip, hook_id=hook, views=str(views))
    return [d[c] for c in run.stats.STATS_COLS]


def test_winners_and_send_on():
    rows = [stat_row("instagram_trial", f"c{i}", f"h{i}", 300, 30 + i * 10) for i in range(8)]
    rows.append(stat_row("instagram_trial", "cw", "hw", 5000, 40))   # winner
    rows.append(stat_row("instagram_trial", "co", "ho", 9000, 200))  # too old
    rows.append(stat_row("instagram", "cx", "hx", 99999, 10))        # clips account, ignored
    winners = run.trial_winners(FakeSheet(rows), NOW)
    assert [(c, h) for c, h, _ in winners] == [("cw", "hw")]
    clips = [Clip("cw", "Lift Off")]
    hooks = [Hook("hw", "x", "Both")]
    got = run.winner_for("tiktok_main", winners, clips, hooks, [], NOW)
    assert got == (clips[0], hooks[0])
    sent = [LogEntry(NOW - timedelta(hours=1), "tiktok_main", "cw", "hw", "Lift Off")]
    assert run.winner_for("tiktok_main", winners, clips, hooks, sent, NOW + timedelta(days=30)) is None


def test_main_books_less_far_ahead():
    settings = {"platforms": "", "trial_reels_profile": "", "main_profile": "WD-HAN",
                "main_platforms": "tiktok", "main_posts_per_day": "1", "posts_per_day": "3",
                "schedule_ahead_hours": "48", "main_schedule_ahead_hours": "12",
                "timezone": "America/New_York", "window_start": "8:00", "window_end": "23:30"}
    due = run.due_now(settings, [], 25, NOW, force=False)
    assert due and all(s.when <= NOW + timedelta(hours=12) for _, s in due)
