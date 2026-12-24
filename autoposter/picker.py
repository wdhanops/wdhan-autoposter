"""Chooses which clip and hook to post next on each platform.

Rules:
- A clip only pairs with hooks for its own song, or hooks marked "Both".
- A clip+hook pair is never reused on the same platform while unused pairs remain.
- The same pair is not used on two platforms within 24 hours (only relaxed as
  a last resort, when the pool is tiny; each post still gets its own cut).
- A hook rests for HOOK_REST_DAYS on a platform, a clip for CLIP_REST_DAYS
  (relaxed automatically when the pool is too small).
- Songs alternate on each platform where possible.
- Clips and hooks added in the last NEW_BOOST_DAYS are picked more often.
- With a song mix (e.g. Lift Off 75, Wild Things 25), each platform's recent posts
  are kept close to those shares. Songs left out of the mix aren't posted, and a song
  with no usable clips hands its turn to the others.
- With a performance model (see performance.py), each pair's chance is scaled by how
  its hook, clip and pairing have done. A pair that works may then run again on the
  same platform once PAIR_REPEAT_DAYS have passed, instead of waiting for every
  untried pair to be used first; untried pairs still get a small edge.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

HOOK_REST_DAYS = 7
CLIP_REST_DAYS = 2
NEW_BOOST_DAYS = 7
PAIR_REPEAT_DAYS = 14
FRESH_EDGE = 1.3
# Near-copy guard: hard minimums on one account that the relaxing steps never go below.
PAIR_MIN_DAYS = 14
CLIP_MIN_HOURS = 44
HOOK_MIN_HOURS = 20
BOTH = "both"


@dataclass(frozen=True)
class Clip:
    clip_id: str
    song: str
    added: datetime | None = None
    name: str = ""
    scene: str = ""  # files that show the same footage share a scene


@dataclass(frozen=True)
class Hook:
    hook_id: str
    text: str
    song: str  # a song name, or "Both"
    added: datetime | None = None


@dataclass(frozen=True)
class LogEntry:
    when: datetime
    platform: str
    clip_id: str
    hook_id: str
    song: str


def _norm(s: str) -> str:
    return (s or "").strip().lower()


def _fits(clip: Clip, hook: Hook) -> bool:
    return _norm(hook.song) in (BOTH, _norm(clip.song))


def too_close(platform: str, clip_id: str, hook_id: str, log: list[LogEntry],
              now: datetime, scenes: dict[str, str] | None = None,
              scene_days: float = 0) -> bool:
    """True if posting this pair on this account now would be a near-copy of a recent post.
    Clips that share a scene (same footage, different files) count as the same clip, and
    with scene_days a scene waits that many days on this account."""
    scenes = scenes or {}
    mine = scenes.get(clip_id) or clip_id
    clip_gap = max(timedelta(hours=CLIP_MIN_HOURS), timedelta(days=scene_days))
    for e in log:
        if e.platform != platform:
            continue
        gap = abs(now - e.when)
        if e.clip_id == clip_id and e.hook_id == hook_id and gap < timedelta(days=PAIR_MIN_DAYS):
            return True
        if (scenes.get(e.clip_id) or e.clip_id) == mine and gap < clip_gap:
            return True
        if e.hook_id == hook_id and gap < timedelta(hours=HOOK_MIN_HOURS):
            return True
    return False


def parse_favor(text: str) -> list[tuple[str, float]]:
    """'handheld jail x3, yellow room x1.5' -> [('handheld jail', 3.0), ('yellow room', 1.5)]."""
    out = []
    for part in (text or "").split(","):
        bits = part.strip().rsplit(" ", 1)
        if len(bits) == 2 and bits[1].lower().lstrip("x").replace(".", "", 1).isdigit():
            out.append((_norm(bits[0]), float(bits[1].lower().lstrip("x"))))
    return [(t, w) for t, w in out if t and w > 0]


def favor_weights(clips: list[Clip], favor: list[tuple[str, float]]) -> dict[str, float]:
    w = {}
    for c in clips:
        for text, mult in favor:
            if text in _norm(c.name):
                w[c.clip_id] = w.get(c.clip_id, 1.0) * mult
    return w


MIX_WINDOW = 20  # recent posts per platform used to keep the song mix on target


def parse_mix(text: str) -> dict[str, float]:
    """'Lift Off 75, Wild Things 25' -> {'lift off': 75.0, 'wild things': 25.0}."""
    mix = {}
    for part in (text or "").split(","):
        bits = part.strip().rsplit(" ", 1)
        if len(bits) == 2:
            try:
                mix[_norm(bits[0])] = max(0.0, float(bits[1].rstrip("%")))
            except ValueError:
                continue
    return {k: v for k, v in mix.items() if v > 0}


def next_song(platform: str, mix: dict[str, float], log: list[LogEntry],
              rng: random.Random) -> list[str]:
    """Songs to try, in order: the one furthest behind its share first."""
    total = sum(mix.values())
    recent = sorted((e for e in log if e.platform == platform and _norm(e.song) in mix),
                    key=lambda e: e.when)[-MIX_WINDOW:]
    def behind(song):
        actual = sum(_norm(e.song) == song for e in recent) / len(recent) if recent else 0.0
        return mix[song] / total - actual
    if recent and max(behind(s) for s in mix) > 0.1:
        return sorted(mix, key=behind, reverse=True)
    first = rng.choices(list(mix), weights=list(mix.values()))[0]
    return [first] + sorted((s for s in mix if s != first), key=behind, reverse=True)


def pick(platform: str, clips: list[Clip], hooks: list[Hook], log: list[LogEntry],
         now: datetime | None = None, rng: random.Random | None = None,
         mix: dict[str, float] | None = None, perf=None,
         favor: dict[str, float] | None = None, scene_days: float = 0,
         _scenes: dict[str, str] | None = None) -> tuple[Clip, Hook] | None:
    now = now or datetime.now(timezone.utc)
    rng = rng or random.Random()
    scenes = _scenes if _scenes is not None else {c.clip_id: _norm(c.scene) for c in clips
                                                  if c.scene.strip()}
    if mix:
        for song in next_song(platform, mix, log, rng):
            mine = [c for c in clips if _norm(c.song) == song]
            got = (pick(platform, mine, hooks, log, now, rng, perf=perf, favor=favor,
                        scene_days=scene_days, _scenes=scenes) if mine else None)
            if got:
                return got
        return None
    pairs = [(c, h) for c in clips for h in hooks if _fits(c, h)]
    if not pairs:
        return None

    mine = [e for e in log if e.platform == platform]
    used_here = {(e.clip_id, e.hook_id) for e in mine}
    used_anywhere_24h = {(e.clip_id, e.hook_id) for e in log if now - e.when < timedelta(hours=24)}
    last_song = max(mine, key=lambda e: e.when).song if mine else None

    def last_use(key_fn, key):
        times = [e.when for e in mine if key_fn(e) == key]
        return max(times) if times else None

    def score(pair, rest_hook: int, rest_clip: int, cross: bool,
              repeat_days: int = 0) -> float | None:
        c, h = pair
        if too_close(platform, c.clip_id, h.hook_id, log, now, scenes, scene_days):
            return None
        if cross and (c.clip_id, h.hook_id) in used_anywhere_24h:
            return None
        if repeat_days:
            lp = last_use(lambda e: (e.clip_id, e.hook_id), (c.clip_id, h.hook_id))
            if lp and now - lp < timedelta(days=repeat_days):
                return None
        lh = last_use(lambda e: e.hook_id, h.hook_id)
        if lh and now - lh < timedelta(days=rest_hook):
            return None
        lc = last_use(lambda e: e.clip_id, c.clip_id)
        if lc and now - lc < timedelta(days=rest_clip):
            return None
        w = (favor or {}).get(c.clip_id, 1.0)
        if last_song and _norm(c.song) != _norm(last_song):
            w *= 3.0
        for added in (c.added, h.added):
            if added and now - added < timedelta(days=NEW_BOOST_DAYS):
                w *= 2.0
        if perf is not None:
            w *= perf.weight(c.clip_id, h.hook_id)
            if (c.clip_id, h.hook_id) not in used_here:
                w *= FRESH_EDGE
        return w

    if perf is not None:
        # Learned mode: one pool, weighted by results; relax rests step by step.
        for rest_hook, rest_clip, cross, repeat in (
                (HOOK_REST_DAYS, CLIP_REST_DAYS, True, PAIR_REPEAT_DAYS), (3, 1, True, 7),
                (1, 0, True, 3), (0, 0, True, 0), (0, 0, False, 0)):
            scored = [(p, score(p, rest_hook, rest_clip, cross, repeat)) for p in pairs]
            scored = [(p, s) for p, s in scored if s]
            if scored:
                total = sum(s for _, s in scored)
                r = rng.uniform(0, total)
                for p, s in scored:
                    r -= s
                    if r <= 0:
                        return p
                return scored[-1][0]
        return None

    fresh = [p for p in pairs if (p[0].clip_id, p[1].hook_id) not in used_here]
    pools = [fresh, pairs] if fresh else [pairs]
    # Relax the rest periods step by step if nothing qualifies.
    for pool in pools:
        for rest_hook, rest_clip, cross in ((HOOK_REST_DAYS, CLIP_REST_DAYS, True), (3, 1, True),
                                            (1, 0, True), (0, 0, True), (0, 0, False)):
            scored = [(p, score(p, rest_hook, rest_clip, cross)) for p in pool]
            scored = [(p, s) for p, s in scored if s]
            if scored:
                if pool is pairs and fresh == []:
                    # Every pair has run here: prefer the ones used longest ago.
                    def age(p):
                        t = [e.when for e in mine if (e.clip_id, e.hook_id) == (p[0].clip_id, p[1].hook_id)]
                        return max(t) if t else datetime.min.replace(tzinfo=timezone.utc)
                    scored.sort(key=lambda ps: age(ps[0]))
                    scored = scored[: max(1, len(scored) // 4)]
                total = sum(s for _, s in scored)
                r = rng.uniform(0, total)
                for p, s in scored:
                    r -= s
                    if r <= 0:
                        return p
                return scored[-1][0]
    return None
