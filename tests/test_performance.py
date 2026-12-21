import random
from collections import Counter
from datetime import datetime, timedelta, timezone

from autoposter import performance
from autoposter.captions import pick_tags
from autoposter.picker import Clip, Hook, LogEntry, pick

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


def row(platform, clip, hook, views, days_ago, tags="#a #b", slot=None):
    t = NOW - timedelta(days=days_ago)
    return {"platform": platform, "clip_id": clip, "hook_id": hook, "views": str(views),
            "posted": t.strftime("%Y-%m-%dT%H:%M:%S%z"), "tags": tags,
            "slot": slot or f"{platform}-{clip}-{hook}-{days_ago}"}


def sample_stats():
    out = []
    for d in range(2, 9):
        out.append(row("youtube", "c1", "good", 3000, d, "#hot #mid"))
        out.append(row("youtube", "c2", "bad", 20, d, "#cold #mid"))
        out.append(row("youtube", "c3", "mid", 600, d, "#mid"))
        out.append(row("instagram", "c1", "good", 300, d, "#hot"))
        out.append(row("instagram", "c2", "bad", 2, d, "#cold"))
        out.append(row("instagram", "c3", "mid", 60, d, "#mid"))
    return out


def test_ranks_by_results_and_hooks_harder_than_clips():
    m = performance.build(sample_stats(), NOW)
    assert m.hook("good") > 1.5 > 1 > m.hook("bad")
    assert m.clip("c1") > 1 > m.clip("c2")
    # A weak hook loses more than a weak clip with the same record.
    assert m.hook("bad") < m.clip("c2")
    assert m.hook("new one") == 1.0 and m.clip("new clip") == 1.0
    assert m.tag("#hot") > m.tag("#mid") > m.tag("#cold")


def test_nothing_is_dropped_for_good_and_old_results_fade():
    m = performance.build(sample_stats(), NOW)
    assert m.hook("bad") >= performance.FLOOR["hook"] > 0
    assert m.clip("c2") >= performance.FLOOR["clip"]
    later = performance.build(sample_stats(), NOW + timedelta(days=42))
    assert later.hook("bad") > m.hook("bad")  # six weeks on, it gets more of a chance again


def test_one_post_doesnt_decide():
    m = performance.build([row("youtube", "c9", "h9", 0, 3), row("youtube", "c1", "h1", 500, 3),
                           row("youtube", "c2", "h2", 500, 3)], NOW)
    assert m.hook("h9") > 0.4


def test_bad_pair_avoided_even_when_parts_are_fine():
    st = []
    for d in range(2, 9):
        st += [row("youtube", "cA", "hX", 1000, d), row("youtube", "cB", "hY", 1000, d),
               row("youtube", "cA", "hY", 1000, d)]
    st += [row("youtube", "cB", "hX", 5, 2), row("youtube", "cB", "hX", 3, 3)]
    m = performance.build(st, NOW)
    assert m.pair("cB", "hX") == performance.PAIR_PENALTY
    assert m.pair("cA", "hX") == 1.0
    assert ("cB", "hX") in m.avoided_pairs()


def test_blocked_youtube_posts_and_stories_are_ignored():
    st = [row("youtube", "long", "h1", 0, 3, slot="s1"), row("instagram_story", "c", "h2", 0, 3)]
    m = performance.build(st, NOW, {("youtube", "s1"): "0.0-128.5"})
    assert m.hook("h1") == 1.0 and m.hook("h2") == 1.0


def test_picker_follows_results_but_still_explores():
    m = performance.build(sample_stats(), NOW)
    clips = [Clip("c1", "Lift Off"), Clip("c2", "Lift Off"), Clip("c3", "Lift Off")]
    hooks = [Hook("good", "g", "Both"), Hook("bad", "b", "Both"), Hook("mid", "m", "Both")]
    rng = random.Random(4)
    counts = Counter()
    for i in range(3000):
        c, h = pick("youtube", clips, hooks, [], now=NOW, rng=rng, perf=m)
        counts[h.hook_id] += 1
    assert counts["good"] > counts["mid"] > counts["bad"] > 0


def test_picker_rests_and_allows_winning_repeats_later():
    m = performance.build(sample_stats(), NOW)
    clips = [Clip("c1", "Lift Off")]
    hooks = [Hook("good", "g", "Both"), Hook("mid", "m", "Both")]
    log = [LogEntry(NOW - timedelta(days=20), "youtube", "c1", "good", "Lift Off"),
           LogEntry(NOW - timedelta(days=2), "youtube", "c1", "mid", "Lift Off")]
    c, h = pick("youtube", clips, hooks, log, now=NOW, rng=random.Random(1), perf=m)
    assert h.hook_id == "good"  # the winner comes back; the hook used 2 days ago rests


def test_weighted_tags():
    w = {"#hot": 3.0, "#cold": 0.1, "#mid": 1.0}.get
    rng = random.Random(2)
    first = Counter(pick_tags(["#hot", "#cold", "#mid"], rng, 1, w)[0] for _ in range(2000))
    assert first["#hot"] > first["#mid"] > first["#cold"] > 0
    assert len(set(pick_tags(["#hot", "#cold", "#mid"], rng, 3, w))) == 3
