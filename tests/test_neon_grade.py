import random
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from autoposter import render, run, stats


def test_neon_style_row():
    st, note = render.style_from_row(["Neon top", "Y", "", "white", "", "", "", "top", "small", "Y"],
                                     {}, effect="Neon")
    assert st.effect == "neon" and st.caps and st.size == "small"
    assert "hard to read" not in note
    _, note = render.style_from_row(["x", "Y", "", "white", "black", "", "", "top", "small", "Y"],
                                    {}, effect="sparkle")
    assert "not recognised" in note


def test_pick_grade_share():
    rng = random.Random(1)
    got = [run.pick_grade({"grade": "moody", "grade_share": "50"}, rng) for _ in range(400)]
    assert 150 < got.count("moody") < 250 and set(got) == {"moody", "none"}
    assert run.pick_grade({"grade": "", "grade_share": "50"}, rng) == "none"


def test_scoreboard_grade_rows():
    now = datetime(2026, 12, 28, tzinfo=timezone.utc)
    old = (now - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%S%z")
    rows = [{"posted": old, "platform": "tiktok", "clip": "c", "song": "Lift Off", "hook": "h",
             "views": str(v), "style": "Neon top", "grade": g}
            for v, g in ((300, "moody"), (100, "none"), (200, ""))]
    out = stats.scoreboard(rows, now)
    kinds = {(r[0], r[1]) for r in out[3:]}
    assert ("Grade", "Moody grade") in kinds and ("Grade", "Original (no grade)") in kinds
    assert ("Look", "Neon top") in kinds
    assert out[3][0] == "Grade"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_neon_and_grade_render(tmp_path):
    src = tmp_path / "src.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1080x1920:d=6:r=30",
                    "-f", "lavfi", "-i", "sine=f=220:d=6", "-shortest", "-c:v", "libx264",
                    "-c:a", "aac", str(src)], check=True)
    st = render.Style("Neon top", "white", False, None, 0.15, None, "small", True, effect="neon")
    out = tmp_path / "out.mp4"
    p = render.Plan(0, 6, st, None, grade="moody")
    render.render(str(src), "Loud and proud.", str(out), p)
    assert render.check_output(str(out), p.total) == []


def test_neon_share_half(monkeypatch):
    monkeypatch.setattr(render, "duration", lambda src: 20.0)
    looks = [render.Style(f"old{i}", "white", True, None, 0.15) for i in range(6)]
    looks += [render.Style(f"neon{i}", "white", False, None, 0.15, effect="neon") for i in range(2)]
    rng = random.Random(3)
    last, neon = None, 0
    for _ in range(2000):
        p = render.plan("x", last, rng, None, looks, effect_share={"neon": 50})
        last = p.style.name
        neon += p.style.effect == "neon"
    assert 900 < neon < 1100
    assert run.effect_shares({"neon_share": "50"}) == {"neon": 50.0}
    assert run.effect_shares({"neon_share": ""}) == {}
