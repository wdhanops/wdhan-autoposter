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
