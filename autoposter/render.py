"""Turns a clip and a hook into a 9:16 video, with real variety between posts.

Each post can differ from the last in ways a viewer would notice:
- which section of the clip it uses, and how long the cut is
- the hook's look (outline, light box or dark box) and its place on screen
- whether the hook stays up the whole time or only for the opening seconds
- whether it opens with a short intro clip (a reaction, a logo sting and so on)

Every render also gets the same quality steps: loudness set to the level the
apps play at, short audio fades so cuts don't click, and text kept inside the
part of the screen the apps' buttons and captions don't cover.
"""
from __future__ import annotations

import json
import os
import random
import re
import subprocess
import tempfile
from dataclasses import dataclass

from PIL import ImageFont

FONT_CANDIDATES = [
    os.environ.get("HOOK_FONT", ""),
    "/usr/share/fonts/opentype/inter/Inter-ExtraBold.otf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
]

W, H = 1080, 1920
# Safe zone: the apps cover roughly the top 10%, the bottom 25% (caption, music
# bar) and a strip on the right (like and share buttons). Text stays inside this.
SAFE_LEFT, SAFE_RIGHT = 90, W - 150
SAFE_TOP, SAFE_BOTTOM = int(H * 0.11), int(H * 0.70)
MAX_TEXT_W = SAFE_RIGHT - SAFE_LEFT
TARGET_LUFS = -14


@dataclass(frozen=True)
class Style:
    name: str
    fontcolor: str
    border: bool
    box: str | None        # box colour, or None for an outline only
    y_frac: float          # where the top of the text block sits
    font: str | None = None        # font file; None means the default font
    size: str = "large"            # small, medium or large
    caps: bool = False             # show the hook in capitals
    border_color: str = "black@0.85"
    effect: str = ""               # "neon": hollow white letters over a soft white glow


# The built-in looks, used when the Styles tab has none switched on.
STYLES = [
    Style("outline-top", "white", True, None, 0.15),
    Style("outline-upper", "white", True, None, 0.24),
    Style("light-box-top", "black", False, "white@0.92", 0.16),
    Style("dark-box-top", "white", False, "black@0.62", 0.16),
    Style("dark-box-middle", "white", False, "black@0.62", 0.38),
]

SIZES = {"large": (80, 74, 68, 62, 56), "medium": (68, 62, 56, 50),
         "small": (58, 52, 48, 44)}
POSITIONS = {"top": 0.15, "upper": 0.24, "middle": 0.38}
COLOUR_NAMES = {"white", "black", "red", "yellow", "orange", "gold", "pink", "hotpink",
                "magenta", "purple", "violet", "blue", "skyblue", "cyan", "aqua", "teal",
                "green", "lime", "gray", "grey", "silver", "brown", "navy", "maroon"}


def parse_colour(v: str) -> str | None:
    """A colour name from COLOUR_NAMES or a hex code like #FFD400. None if not valid."""
    v = (v or "").strip().lower().replace(" ", "")
    if v in COLOUR_NAMES:
        return "gray" if v == "grey" else v
    m = re.fullmatch(r"#?([0-9a-f]{6})", v)
    return f"0x{m.group(1).upper()}" if m else None


EFFECTS = ("neon",)

# The brand kit's "Moody" grade (Canva: Brightness -8, Contrast +15, Highlights -10,
# Shadows -20, Saturation -40, Vibrance -10, Vignette +25), as ffmpeg filters.
GRADES = {
    "moody": ("eq=brightness=-0.03:contrast=1.12:saturation=0.62,"
              "curves=all='0/0 0.25/0.205 0.5/0.49 0.8/0.765 1/0.955',"
              "vibrance=intensity=-0.10,vignette=angle=0.55"),
}


def style_from_row(r: list[str], fonts: dict[str, str], effect: str = "") -> tuple[Style | None, str]:
    """Build a Style from one Styles-tab row. Returns (style or None, note).
    Columns: name, active, font file, text colour, outline colour, box colour,
    box opacity, position, size, all caps. effect comes from the Effect column (L)."""
    r = [(c or "").strip() for c in r] + [""] * (10 - len(r))
    name, _, font_name, text_c, outline_c, box_c, opacity, pos, size, caps = r[:10]
    notes = []
    font = None
    if font_name:
        font = fonts.get(font_name.lower()) or fonts.get(os.path.splitext(font_name)[0].lower())
        if not font:
            notes.append("font not found in the Fonts folder, using the default")
    fontcolor = parse_colour(text_c or "white")
    if not fontcolor:
        return None, f"text colour '{text_c}' not recognised; use a name like white or a code like #FFD400"
    border_color = None
    if outline_c:
        border_color = parse_colour(outline_c)
        if not border_color:
            return None, f"outline colour '{outline_c}' not recognised"
    box = None
    if box_c:
        bc = parse_colour(box_c)
        if not bc:
            return None, f"box colour '{box_c}' not recognised"
        try:
            op = float(opacity.rstrip("%")) if opacity else 80.0
        except ValueError:
            op = 80.0
            notes.append("box opacity not a number, using 80")
        op = min(100.0, max(10.0, op))
        box = f"{bc}@{op / 100:.2f}"
    p = pos.lower().rstrip("%")
    if p in POSITIONS:
        y = POSITIONS[p]
    else:
        try:
            y = float(p) / 100
        except ValueError:
            y = 0.15
            if pos:
                notes.append("position not recognised, using top")
    y = min(0.60, max(0.11, y))
    sz = size.lower() or "large"
    if sz not in SIZES:
        notes.append("size not recognised, using large")
        sz = "large"
    fx = (effect or "").strip().lower()
    if fx and fx not in EFFECTS:
        notes.append(f"effect '{effect.strip()}' not recognised; use neon or leave it blank")
        fx = ""
    if fx == "neon" and box:
        notes.append("neon letters skip the box")
        box = None
    if not border_color and not box and not fx:
        notes.append("no outline or box, so the text may be hard to read on bright video")
    style = Style(name or "custom", fontcolor, bool(border_color), box, y, font, sz,
                  caps.lower() in ("y", "yes", "true", "1"), border_color or "black@0.85", fx)
    return style, "; ".join(notes)


MAX_INTRO_SECONDS = 4.0


@dataclass(frozen=True)
class Intro:
    path: str
    seconds: float        # how much of the intro is used
    own_sound: bool       # True: intro's own audio, then the song. False: song under it.


@dataclass(frozen=True)
class Plan:
    start: float
    length: float
    style: Style
    hook_seconds: float | None   # None: hook stays up the whole clip
    intro: Intro | None = None
    grade: str = ""              # a key of GRADES, or "" for the clip as it is

    @property
    def total(self) -> float:
        return self.length + (self.intro.seconds if self.intro else 0)

    def describe(self) -> str:
        hold = "full" if self.hook_seconds is None else f"{self.hook_seconds:.1f}s"
        text = f"{self.start:.1f}-{self.start + self.length:.1f}s, {self.style.name}, hook {hold}"
        if self.grade:
            text += f", {self.grade} grade"
        if self.intro:
            text += f", intro {self.intro.seconds:.1f}s ({'own sound' if self.intro.own_sound else 'song under'})"
        return text


def has_audio(path: str) -> bool:
    return any(s.get("codec_type") == "audio" for s in probe(path).get("streams", []))


def make_intro(path: str, sound: str = "") -> Intro:
    """sound: "own", "song" or blank (own sound if the file has any audio)."""
    secs = min(duration(path), MAX_INTRO_SECONDS)
    sound = (sound or "").strip().lower()
    own = has_audio(path) and sound != "song"
    if sound == "own" and not has_audio(path):
        own = False
    return Intro(path, round(secs, 2), own)


def find_font() -> str:
    for f in FONT_CANDIDATES:
        if f and os.path.exists(f):
            return f
    raise FileNotFoundError("No bold font found; set HOOK_FONT to a .ttf/.otf path")


def probe(path: str) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=duration:stream=codec_type,width,height", "-of", "json", path],
        check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def duration(path: str) -> float:
    return float(probe(path)["format"]["duration"])


# ---------- hook text ----------

def layout(text: str, font_path: str, max_lines: int = 5,
           sizes: tuple[int, ...] = SIZES["large"]) -> tuple[str, int] | None:
    """Wrap the hook to fit the safe width. Returns (wrapped text, font size),
    or None if it can't fit legibly (then the hook is too long for the screen)."""
    words = " ".join(text.split()).split(" ")
    for size in sizes:
        font = ImageFont.truetype(font_path, size)
        lines, cur = [], ""
        for w in words:
            trial = f"{cur} {w}".strip()
            if font.getlength(trial) <= MAX_TEXT_W:
                cur = trial
            elif not cur:          # one word wider than the screen
                cur = None
                break
            else:
                lines.append(cur)
                cur = w
        if cur is None:
            continue
        lines.append(cur)
        if len(lines) <= max_lines:
            return "\n".join(lines), size
    return None


def hook_fits(text: str, font_path: str | None = None, style: Style | None = None) -> bool:
    if style:
        return bool(text.strip()) and style_layout(text, style) is not None
    return bool(text.strip()) and layout(text, font_path or find_font()) is not None


def style_layout(text: str, style: Style) -> tuple[str, int] | None:
    shown = text.upper() if style.caps else text
    return layout(shown, style.font or find_font(), sizes=SIZES.get(style.size, SIZES["large"]))


# ---------- choosing the cut ----------

def _measure(src: str, start: float, length: float) -> tuple[float, float]:
    """(share of the cut that is black, mean volume in dB) for one section."""
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-ss", f"{start:.2f}", "-t", f"{length:.2f}", "-i", src,
         "-vf", "blackdetect=d=0.3:pix_th=0.10", "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True)
    err = r.stderr
    black = sum(float(d) for d in re.findall(r"black_duration:([\d.]+)", err))
    m = re.search(r"mean_volume:\s*(-?[\d.]+|-inf) dB", err)
    mean = float(m.group(1)) if m and m.group(1) != "-inf" else -99.0
    return black / max(length, 0.1), mean


def plan(src: str, last_style: str | None, rng: random.Random, intro: Intro | None = None,
         styles: list[Style] | None = None, full_share: float = 60,
         hook_min: float = 3.5, hook_max: float = 6.0,
         effect_share: dict[str, float] | None = None) -> Plan:
    # Clips are used whole, at the length they were uploaded.
    start, length = 0.0, duration(src)
    if intro and not intro.own_sound:
        length = min(length, max(1.0, duration(src) - start - intro.seconds))
    pool = styles or STYLES
    # effect_share, e.g. {"neon": 50}: that percent of posts use a look with that effect,
    # and the other looks share the rest. Groups with no look that fits are skipped.
    if effect_share:
        roll, acc = rng.uniform(0, 100), 0.0
        chosen = None
        for fx, share in effect_share.items():
            acc += share
            if roll < acc:
                chosen = fx
                break
        groups = {fx: [s for s in pool if s.effect == fx] for fx in effect_share}
        plain = [s for s in pool if s.effect not in effect_share]
        group = groups.get(chosen) if chosen else plain
        pool = group or plain or pool
    style = rng.choice([s for s in pool if s.name != last_style] or pool)
    lead = intro.seconds if intro else 0
    lo, hi = sorted((max(1.0, hook_min), max(1.0, hook_max)))
    hook_seconds = (None if rng.uniform(0, 100) < full_share
                    else round(min(length + lead - 1, lead + rng.uniform(lo, hi)), 1))
    return Plan(start, length, style, hook_seconds if hook_seconds and hook_seconds > 2 else None,
                intro)


# ---------- rendering ----------

def _esc(p: str) -> str:
    return p.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def render(src: str, hook_text: str, out_path: str, p: Plan, font: str | None = None) -> str:
    font = p.style.font or font or find_font()
    shown = hook_text.upper() if p.style.caps else hook_text
    fitted = layout(shown, font, sizes=SIZES.get(p.style.size, SIZES["large"]))
    if not fitted:
        raise ValueError("hook too long to fit on screen")
    wrapped, size = fitted
    n_lines = wrapped.count("\n") + 1
    block_h = n_lines * size + (n_lines - 1) * 14
    y = int(H * p.style.y_frac)
    y = max(SAFE_TOP, min(y, SAFE_BOTTOM - block_h))
    L = p.length
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as tf:
        tf.write(wrapped)
        text_file = tf.name
    try:
        T = p.total
        draw = [f"fontfile='{_esc(font)}'", f"textfile='{_esc(text_file)}'",
                f"fontsize={size}", "line_spacing=14",
                "text_align=center", f"x=(w-text_w)/2-30", f"y={y}"]
        neon = p.style.effect == "neon"
        if neon:
            draw.append("fontcolor=white")  # draws the letter shapes for the mask
        else:
            draw.append(f"fontcolor={p.style.fontcolor}")
            if p.style.border:
                draw += [f"borderw={max(4, size // 11)}", f"bordercolor={p.style.border_color}"]
            if p.style.box:
                draw += ["box=1", f"boxcolor={p.style.box}", "boxborderw=26"]
        # Fade the hook in over a quarter second; if it is timed, fade it out too.
        if p.hook_seconds:
            hs = p.hook_seconds
            draw.append(f"alpha='if(lt(t,0.25),t/0.25,if(gt(t,{hs - 0.3:.2f}),"
                        f"max(0,({hs:.2f}-t)/0.3),1))'")
            draw.append(f"enable='lt(t,{hs:.2f})'")
        else:
            draw.append("alpha='min(1,t/0.25)'")
        fit = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,fps=30,format=yuv420p"
        aud = "aformat=sample_rates=48000:channel_layouts=stereo"
        song_first = not p.intro or not p.intro.own_sound
        fade = "afade=t=in:d=0.12," if (p.start > 0 and song_first) else ""
        finish = (f"loudnorm=I={TARGET_LUFS}:TP=-1.5:LRA=11,"
                  f"{fade}afade=t=out:st={max(0, T - 0.6):.2f}:d=0.6")
        grade = f"{GRADES[p.grade]}," if p.grade in GRADES else ""

        def finish_video(src_label: str) -> str:
            """The grade, then the hook, from src_label to [v]."""
            if not neon:
                return f"[{src_label}]{grade}drawtext={':'.join(draw)}[v]"
            # Hollow letters: the letter shapes grown a little, minus the shapes shrunk a
            # little, leaves an outline. A blurred copy of that outline is the neon glow.
            ring = max(1, round(size / 40))
            canvas = f"color=c=black:s={W}x{H}:r=30:d={T:.2f},format=gray"
            white = f"color=c=white:s={W}x{H}:r=30:d={T:.2f},format=rgba"
            return (f"[{src_label}]{grade}null[gbase];"
                    f"{canvas},drawtext={':'.join(draw)},split=2[nm1][nm2];"
                    f"[nm1]{','.join(['dilation'] * (ring + 1))}[nout];"
                    f"[nm2]{','.join(['erosion'] * ring)}[nin];"
                    f"[nout][nin]blend=all_mode=difference,split=2[nring][nr2];"
                    f"[nr2]gblur=sigma={max(6, size // 7)},lut=y='min(200,val*2.5)'[nglow];"
                    f"{white}[nw1];{white}[nw2];"
                    f"[nw1][nglow]alphamerge[ngl];[nw2][nring]alphamerge[nrg];"
                    f"[gbase][ngl]overlay=shortest=1[nb];[nb][nrg]overlay=shortest=1,format=yuv420p[v]")

        if not p.intro:
            inputs = ["-ss", f"{p.start:.2f}", "-t", f"{L:.2f}", "-i", src]
            graph = f"[0:v]{fit}[cv];{finish_video('cv')};[0:a]{finish}[a]"
        elif p.intro.own_sound:
            I = p.intro.seconds
            inputs = ["-ss", f"{p.start:.2f}", "-t", f"{L:.2f}", "-i", src,
                      "-t", f"{I:.2f}", "-i", p.intro.path]
            graph = (f"[1:v]{fit}[iv];[0:v]{fit}[sv];[1:a]{aud},afade=t=out:st={max(0, I - 0.15):.2f}:d=0.15[ia];"
                     f"[0:a]{aud},afade=t=in:d=0.1[sa];"
                     f"[iv][ia][sv][sa]concat=n=2:v=1:a=1[cv][ca];{finish_video('cv')};[ca]{finish}[a]")
        else:
            I = p.intro.seconds
            inputs = ["-ss", f"{p.start:.2f}", "-t", f"{I + L:.2f}", "-i", src,
                      "-ss", f"{p.start + I:.2f}", "-t", f"{L:.2f}", "-i", src,
                      "-t", f"{I:.2f}", "-i", p.intro.path]
            graph = (f"[2:v]{fit}[iv];[1:v]{fit}[sv];[iv][sv]concat=n=2:v=1:a=0[cv];"
                     f"{finish_video('cv')};[0:a]{aud},{finish}[a]")
        cmd = ["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", graph,
               "-map", "[v]", "-map", "[a]", "-t", f"{T:.2f}",
               "-c:v", "libx264", "-profile:v", "high", "-preset", "medium", "-crf", "20",
               "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
               "-movflags", "+faststart", out_path]
        subprocess.run(cmd, check=True)
    finally:
        os.unlink(text_file)
    return out_path


def check_output(path: str, expected_len: float) -> list[str]:
    """Problems with a finished video; an empty list means it's fine to post."""
    problems = []
    info = probe(path)
    kinds = {s.get("codec_type") for s in info.get("streams", [])}
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), {})
    if (v.get("width"), v.get("height")) != (W, H):
        problems.append(f"size {v.get('width')}x{v.get('height')}")
    if "audio" not in kinds:
        problems.append("no audio")
    d = float(info["format"]["duration"])
    if abs(d - expected_len) > 0.6:
        problems.append(f"length {d:.1f}s, expected {expected_len:.1f}s")
    if d < 5:
        problems.append("shorter than 5s")
    black, mean = _measure(path, 0, d)
    if black > 0.3:
        problems.append(f"{black:.0%} black")
    if mean < -40:
        problems.append("near silent")
    return problems
