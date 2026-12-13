import random

from autoposter import captions


def test_pick_tags_caps_at_three():
    tags = [f"tag{i}" for i in range(40)]
    for seed in range(50):
        got = captions.pick_tags(tags, random.Random(seed), 3)
        assert len(got) == 3 and len(set(got)) == 3


def test_build_uses_max_tags():
    cap = captions.build("Lift Off", "Rock got loud again.", "instagram",
                         [f"t{i}" for i in range(20)], rng=random.Random(1), max_tags=3)
    assert cap["caption"].count("#") == 3
