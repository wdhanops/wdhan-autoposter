import random
from datetime import datetime, timedelta, timezone

from autoposter.picker import Clip, Hook, LogEntry, pick

NOW = datetime(2026, 12, 12, 17, 0, tzinfo=timezone.utc)
clips = [Clip("c1", "Lift Off"), Clip("c2", "Lift Off"), Clip("c3", "Wild Things")]
hooks = [Hook("h1", "a", "Lift Off"), Hook("h2", "b", "Wild Things"), Hook("h3", "c", "Both"),
         Hook("h4", "d", "Both")]


def test_song_match():
    rng = random.Random(1)
    for _ in range(200):
        c, h = pick("tiktok", clips, hooks, [], now=NOW, rng=rng)
        assert h.song == "Both" or h.song == c.song


def test_no_repeat_and_rest():
    rng = random.Random(2)
    log = []
    seen = set()
    for day in range(6):
        for slot in range(3):
            t = NOW + timedelta(days=day, hours=slot * 5)
            c, h = pick("tiktok", clips, hooks, log, now=t, rng=rng)
            if len(seen) < 8:  # 8 valid pairs exist
                assert (c.clip_id, h.hook_id) not in seen
            seen.add((c.clip_id, h.hook_id))
            log.append(LogEntry(t, "tiktok", c.clip_id, h.hook_id, c.song))


def test_cross_platform_24h():
    log = [LogEntry(NOW - timedelta(hours=1), "youtube", "c1", "h1", "Lift Off")]
    rng = random.Random(3)
    for _ in range(100):
        c, h = pick("tiktok", clips, hooks, log, now=NOW, rng=rng)
        assert (c.clip_id, h.hook_id) != ("c1", "h1")


def test_alternates_song():
    log = [LogEntry(NOW - timedelta(hours=5), "instagram", "c3", "h2", "Wild Things")]
    rng = random.Random(4)
    lift = sum(pick("instagram", clips, hooks, log, now=NOW, rng=rng)[0].song == "Lift Off"
               for _ in range(300))
    assert lift > 200
