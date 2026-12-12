import random
from datetime import datetime, timedelta, timezone

from autoposter.run import choose_intro

NOW = datetime(2027, 2, 1, tzinfo=timezone.utc)
INTROS = [{"id": "a", "name": "", "sound": "", "song": ""},
          {"id": "b", "name": "", "sound": "", "song": ""},
          {"id": "c", "name": "", "sound": "", "song": "Lift Off"}]


def test_share_zero_means_no_intros():
    rng = random.Random(1)
    assert all(choose_intro(INTROS, "Wild Things", [], 0, rng) is None for _ in range(50))


def test_share_roughly_respected():
    rng = random.Random(2)
    used = sum(choose_intro(INTROS, "Wild Things", [], 40, rng) is not None for _ in range(1000))
    assert 330 < used < 470


def test_song_specific_intro_only_on_its_song():
    rng = random.Random(3)
    picks = {choose_intro(INTROS, "Wild Things", [], 100, rng)["id"] for _ in range(100)}
    assert "c" not in picks


def test_least_recently_used_comes_next():
    rows = [{"intro": "a", "when": NOW - timedelta(hours=1)},
            {"intro": "b", "when": NOW - timedelta(hours=5)}]
    rng = random.Random(4)
    assert choose_intro(INTROS, "Wild Things", rows, 100, rng)["id"] == "b"
