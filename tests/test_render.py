from autoposter import render


def test_short_hook_fits_and_long_one_doesnt():
    font = render.find_font()
    assert render.hook_fits("This part hits different live", font)
    assert not render.hook_fits("word " * 80, font)


def test_wrapped_lines_inside_safe_width():
    from PIL import ImageFont
    font = render.find_font()
    wrapped, size = render.layout("A fairly long hook that has to wrap over a few lines on screen", font)
    f = ImageFont.truetype(font, size)
    assert all(f.getlength(line) <= render.MAX_TEXT_W for line in wrapped.split("\n"))


def test_plan_uses_whole_clip(tmp_path):
    import random
    import subprocess
    from autoposter import render
    src = str(tmp_path / "clip.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=1080x1920:d=16.7:r=30",
                    "-f", "lavfi", "-i", "sine=f=220:d=16.7", "-shortest", "-c:v", "libx264", "-c:a", "aac", src],
                   check=True)
    for seed in range(5):
        p = render.plan(src, None, random.Random(seed))
        assert p.start == 0.0
        assert abs(p.length - render.duration(src)) < 0.05
