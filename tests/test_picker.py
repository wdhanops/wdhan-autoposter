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
    for day in range(8):  # 8 pairs, each waits 14 days once used
        for slot in range(1):  # the near-copy guard spaces a clip ~2 days on one account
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


def test_song_mix_keeps_to_shares():
    import random as _r
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz
    from autoposter import picker as P
    now = _dt(2026, 12, 20, tzinfo=_tz.utc)
    clips = [P.Clip(f"L{i}", "Lift Off") for i in range(6)] + [P.Clip(f"W{i}", "Wild Things") for i in range(6)]
    hooks = [P.Hook(f"H{i}", "x", "Both") for i in range(40)]
    mix = P.parse_mix("Lift Off 75, Wild Things 25%")
    assert mix == {"lift off": 75.0, "wild things": 25.0}
    log, rng = [], _r.Random(3)
    for i in range(200):
        t = now + _td(hours=8 * i)
        c, h = P.pick("instagram", clips, hooks, log, now=t, rng=rng, mix=mix)
        log.append(P.LogEntry(t, "instagram", c.clip_id, h.hook_id, c.song))
    share = sum(e.song == "Lift Off" for e in log) / len(log)
    assert 0.70 <= share <= 0.80


def test_song_mix_falls_back_when_a_song_has_no_clips():
    from autoposter import picker as P
    clips = [P.Clip("L1", "Lift Off")]
    hooks = [P.Hook("H1", "x", "Both")]
    got = P.pick("instagram", clips, hooks, [], mix=P.parse_mix("Lift Off 75, Wild Things 25"))
    assert got and got[0].clip_id == "L1"
    assert P.pick("instagram", clips, hooks, [], mix=P.parse_mix("Wild Things 100")) is None
