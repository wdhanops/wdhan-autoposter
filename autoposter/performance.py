"""Learns from the Stats tab what is working, and turns it into picking weights.

How it judges a post: views against a typical post on the same platform (views on
TikTok and Facebook aren't comparable), measured on a log scale so one viral post
doesn't drown out everything else. Posts under a day old aren't judged yet.

How it learns, like a social media manager would:
- Recent weeks count most. Each post's result fades with a two-week half-life, so the
  poster keeps re-ranking week over week instead of living off one good Tuesday.
- Nothing is judged on one post. Every hook, clip and hashtag starts at "typical" and
  only moves away from it as posts pile up.
- Hooks are judged harder than clips. A weak hook is cut back sharply; a weak clip only
  gently, because the footage is the harder thing to replace.
- A clip and hook that flopped together are avoided as a pair, even when each does
  fine with other partners.
- Nothing is dropped for good. Weak hooks and clips keep a small chance, and as their
  old results fade they drift back toward typical and get another go a few weeks on.
- Posting times are judged the same way, per account, in two-hour blocks of the
  local day, with a slower three-week fade since each block gets fewer posts.
- Posts that a platform blocked (a YouTube Short over a minute with a music claim)
  say nothing about the hook or clip, so they're left out.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

SCORE_AFTER = timedelta(hours=24)
HALF_LIFE_DAYS = 14
PRIOR_POSTS = 3.0      # results lean toward typical until about this many posts' worth
SMOOTH = 10            # views added to both sides so 0 vs 3 views isn't a huge swing
CLAMP = 2.0            # one post counts as at most ~7x better or worse than typical
POWER = {"hook": 1.6, "clip": 0.7, "tag": 0.8, "time": 1.2}
FLOOR = {"hook": 0.08, "clip": 0.35, "tag": 0.25, "time": 0.25}
CEILING = {"hook": 4.0, "clip": 2.5, "tag": 2.5, "time": 3.0}
TIME_HALF_LIFE_DAYS = 21
TIME_BLOCK_HOURS = 2
PAIR_PRIOR = 1.0
PAIR_BAD = math.log(0.5)   # a pair at under half of typical views
PAIR_MIN = 1.5             # ...over about two posts' worth of evidence
PAIR_PENALTY = 0.12
YOUTUBE_BLOCK_SECONDS = 60


def _parse(v: str) -> datetime | None:
    try:
        return datetime.strptime(v, "%Y-%m-%dT%H:%M:%S%z")
    except (TypeError, ValueError):
        return None


def _int(v) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def base_platform(p: str) -> str:
    for suffix in ("_story", "_trial", "_main"):
        if p.endswith(suffix):
            return p[: -len(suffix)]
    return p


@dataclass
class _Tally:
    w: float = 0.0       # faded number of posts
    total: float = 0.0   # faded sum of log scores
    recent: list = field(default_factory=list)  # log scores from the last 7 days

    def add(self, score: float, fade: float, fresh: bool) -> None:
        self.w += fade
        self.total += fade * score
        if fresh:
            self.recent.append(score)

    def estimate(self, prior: float = PRIOR_POSTS) -> float:
        return self.total / (self.w + prior)


def time_block(local: datetime) -> int:
    """Start hour of the two-hour block a local time falls in."""
    return local.hour // TIME_BLOCK_HOURS * TIME_BLOCK_HOURS


def block_label(start: int) -> str:
    def h(x):
        x %= 24
        return f"{12 if x % 12 == 0 else x % 12} {'AM' if x < 12 else 'PM'}"
    return f"{h(start)} to {h(start + TIME_BLOCK_HOURS)}"


@dataclass
class Model:
    tallies: dict = field(default_factory=dict)   # (kind, key) -> _Tally
    tz: str = "America/New_York"

    def time(self, platform: str, when: datetime) -> float:
        """How well this account has done at this time of day (1 = typical)."""
        local = when.astimezone(ZoneInfo(self.tz)) if when.tzinfo else when
        return self._mult("time", (platform, time_block(local)))

    def time_weight(self, platform: str):
        return lambda when: self.time(platform, when)

    def times(self) -> list[tuple[str, int]]:
        return sorted(k for (kind, k) in self.tallies if kind == "time")

    def _mult(self, kind: str, key) -> float:
        t = self.tallies.get((kind, key))
        if not t:
            return 1.0
        m = math.exp(POWER[kind] * t.estimate())
        return max(FLOOR[kind], min(CEILING[kind], m))

    def hook(self, hook_id: str) -> float:
        return self._mult("hook", hook_id)

    def clip(self, clip_id: str) -> float:
        return self._mult("clip", clip_id)

    def tag(self, tag: str) -> float:
        return self._mult("tag", tag.lower())

    def pair(self, clip_id: str, hook_id: str) -> float:
        t = self.tallies.get(("pair", (clip_id, hook_id)))
        if t and t.w >= PAIR_MIN and t.estimate(PAIR_PRIOR) < PAIR_BAD:
            return PAIR_PENALTY
        return 1.0

    def weight(self, clip_id: str, hook_id: str) -> float:
        return self.hook(hook_id) * self.clip(clip_id) * self.pair(clip_id, hook_id)

    def call(self, kind: str, key) -> str:
        """The poster's plan for this hook, clip or hashtag, in words."""
        k = key.lower() if kind == "tag" else key
        if (kind, k) not in self.tallies:
            return "New: getting a fair try"
        if kind == "time":
            m = self._mult(kind, k)
            return ("Favored" if m >= 1.35 else "Used less" if m < 0.65 else "Normal")
        m = self._mult(kind, k)
        if m <= FLOOR[kind] * 1.05:
            return "Resting: rarely used, gets another go in a few weeks"
        if m < 0.65:
            return "Cut back"
        if m >= 1.35:
            return "Favored"
        return "Normal"

    def recent_score(self, kind: str, key) -> int | None:
        k = key.lower() if kind == "tag" else key
        t = self.tallies.get((kind, k))
        if not t or not t.recent:
            return None
        return round(100 * math.exp(statistics.mean(t.recent)))

    def avoided_pairs(self) -> list[tuple[str, str]]:
        return [k for (kind, k) in self.tallies if kind == "pair" and self.pair(*k) < 1]


def blocked(row: dict, cuts: dict) -> bool:
    if base_platform(row.get("platform", "")) != "youtube":
        return False
    cut = cuts.get((row.get("platform"), row.get("slot")), "")
    try:
        a, b = (float(x) for x in cut.split("-"))
    except ValueError:
        return False
    return b - a > YOUTUBE_BLOCK_SECONDS + 0.5


def build(stats: list[dict], now: datetime, cuts: dict | None = None,
          tz: str = "America/New_York") -> Model:
    """stats: Stats tab rows as dicts. cuts: (platform, slot) -> "start-end" from the Log."""
    cuts = cuts or {}
    scored = []
    for s in stats:
        p = s.get("platform", "")
        if p.endswith("_story"):
            continue  # a story repeats its reel, so it would count the pair twice
        views, posted = _int(s.get("views")), _parse(s.get("posted", ""))
        if views is None or not posted or now - posted < SCORE_AFTER or blocked(s, cuts):
            continue
        scored.append((s, views, posted))
    typical = {}
    for p in {s["platform"] for s, _, _ in scored}:
        typical[p] = statistics.median(v for s, v, _ in scored if s["platform"] == p)

    model = Model(tz=tz)
    zone = ZoneInfo(tz)
    for s, views, posted in scored:
        score = math.log((views + SMOOTH) / (typical[s["platform"]] + SMOOTH))
        score = max(-CLAMP, min(CLAMP, score))
        age = (now - posted).total_seconds() / 86400
        fade = 0.5 ** (age / HALF_LIFE_DAYS)
        fresh = age <= 8  # judged within the last week (posts need a day to settle)
        keys = [("hook", s.get("hook_id", "")), ("clip", s.get("clip_id", "")),
                ("pair", (s.get("clip_id", ""), s.get("hook_id", "")))]
        keys += [("tag", t.lower()) for t in (s.get("tags") or "").split()]
        for k in keys:
            if k[1] and k[1] != ("", ""):
                model.tallies.setdefault(k, _Tally()).add(score, fade, fresh)
        tk = ("time", (s["platform"], time_block(posted.astimezone(zone))))
        model.tallies.setdefault(tk, _Tally()).add(
            score, 0.5 ** (age / TIME_HALF_LIFE_DAYS), fresh)
    return model
