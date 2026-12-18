"""Writes the caption, YouTube title and hashtags for a post.

Captions never quote lyrics: the model is told the song name, the on-screen
hook and the clip's notes, and nothing else about the song's words.
"""
from __future__ import annotations

import os
import random

MODEL = "claude-opus-5-5"

SYSTEM = (
    "You write short social captions for WD-HAN, a band, posting clips of its own songs "
    "on an official band-run account. Rules: one or two short sentences, plain and human, "
    "no emoji spam (one emoji at most), no hashtags (they are added separately), "
    "never quote, paraphrase or invent song lyrics, never repeat the on-screen hook word for word, "
    "never claim chart positions, numbers or facts you were not given. "
    "End with a light nudge to listen to the full song. Reply with the caption text only."
)

FALLBACKS = [
    "{song} by WD-HAN. Full song out now.",
    "A little piece of {song}. The whole thing is out now.",
    "{song}, straight from the band. Go hear the full track.",
    "This part of {song} lives in our heads. Full song out now.",
]


def _model_caption(song: str, hook: str, platform: str, clip_notes: str) -> str | None:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    import anthropic

    client = anthropic.Anthropic()
    prompt = (
        f"Platform: {platform}\nSong: {song}\nText on screen: {hook}\n"
        f"Clip notes: {clip_notes or 'none'}\nWrite the caption."
    )
    try:
        resp = client.beta.messages.create(
            model=MODEL,
            max_tokens=1024,
            system=SYSTEM,
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": prompt}],
        )
    except anthropic.APIStatusError:
        return None
    except anthropic.APIConnectionError:
        return None
    if resp.stop_reason == "refusal":
        return None
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    return text[:300] or None


def pick_tags(tags: list[str], rng: random.Random, n: int = 3, weight=None) -> list[str]:
    """n hashtags without repeats. weight(tag) -> number makes stronger tags likelier."""
    clean = list(dict.fromkeys(t if t.startswith("#") else f"#{t}" for t in (t.strip() for t in tags) if t))
    if not clean or n < 1:
        return []
    if weight is None:
        return rng.sample(clean, k=min(len(clean), n))
    pool, out = list(clean), []
    while pool and len(out) < n:
        ws = [max(weight(t), 1e-6) for t in pool]
        t = rng.choices(pool, weights=ws)[0]
        out.append(t)
        pool.remove(t)
    return out


def build(song: str, hook: str, platform: str, tags: list[str], clip_notes: str = "",
          rng: random.Random | None = None, max_tags: int = 3, tag_weight=None) -> dict:
    rng = rng or random.Random()
    line = _model_caption(song, hook, platform, clip_notes) or rng.choice(FALLBACKS).format(song=song)
    chosen = pick_tags(tags, rng, max_tags, tag_weight)
    caption = (line + "\n\n" + " ".join(chosen)).strip()
    yt_title = f"{hook.strip()} | {song} by WD-HAN"
    if len(yt_title) > 90:
        yt_title = f"{song} by WD-HAN"
    return {"caption": caption, "youtube_title": yt_title + " #shorts",
            "youtube_tags": [t.lstrip("#") for t in chosen] + ["WD-HAN", song]}
