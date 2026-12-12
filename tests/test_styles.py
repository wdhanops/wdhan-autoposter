from autoposter import render

FONTS = {"bebas.ttf": "/x/bebas.ttf", "bebas": "/x/bebas.ttf"}


def test_full_row():
    st, note = render.style_from_row(
        ["Yellow caps", "Y", "Bebas", "#ffd400", "black", "", "", "middle", "medium", "Y"], FONTS)
    assert st.font == "/x/bebas.ttf" and st.fontcolor == "0xFFD400"
    assert st.border and st.border_color == "black" and st.box is None
    assert st.y_frac == 0.38 and st.size == "medium" and st.caps and note == ""


def test_box_and_percent_position():
    st, _ = render.style_from_row(["Box", "Y", "", "black", "", "white", "90", "30%", "", ""], {})
    assert st.box == "white@0.90" and abs(st.y_frac - 0.30) < 1e-9 and st.font is None


def test_bad_colour_rejected():
    st, note = render.style_from_row(["Bad", "Y", "", "sparkly", "", "", "", "", "", ""], {})
    assert st is None and "not recognised" in note


def test_missing_font_and_unreadable_note():
    st, note = render.style_from_row(["Plain", "Y", "Nope.otf", "white", "", "", "", "top", "", ""], {})
    assert st.font is None and "font not found" in note and "hard to read" in note


def test_position_kept_on_screen():
    st, _ = render.style_from_row(["Low", "Y", "", "white", "black", "", "", "95", "", ""], {})
    assert st.y_frac == 0.60
