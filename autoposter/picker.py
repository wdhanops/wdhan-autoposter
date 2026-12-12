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
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

HOOK_REST_DAYS = 7
CLIP_REST_DAYS = 2
NEW_BOOST_DAYS = 7
BOTH = "both"


@dataclass(frozen=True)
class Clip:
    clip_id: str
    song: str
    added: datetime | None = None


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


def pick(platform: str, clips: list[Clip], hooks: list[Hook], log: list[LogEntry],
         now: datetime | None = None, rng: random.Random | None = None) -> tuple[Clip, Hook] | None:
    now = now or datetime.now(timezone.utc)
    rng = rng or random.Random()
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

    def score(pair, rest_hook: int, rest_clip: int, cross: bool) -> float | None:
        c, h = pair
        if cross and (c.clip_id, h.hook_id) in used_anywhere_24h:
            return None
        lh = last_use(lambda e: e.hook_id, h.hook_id)
        if lh and now - lh < timedelta(days=rest_hook):
            return None
        lc = last_use(lambda e: e.clip_id, c.clip_id)
        if lc and now - lc < timedelta(days=rest_clip):
            return None
        w = 1.0
        if last_song and _norm(c.song) != _norm(last_song):
            w *= 3.0
        for added in (c.added, h.added):
            if added and now - added < timedelta(days=NEW_BOOST_DAYS):
                w *= 2.0
        return w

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
