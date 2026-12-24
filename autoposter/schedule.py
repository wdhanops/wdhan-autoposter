"""Decides when each platform posts, so times shift from day to day.

With results to learn from (see learned_plan below), times are drawn across the
whole window, weighted toward the two-hour blocks that have done best on that
account, while about a third of posts still land anywhere to keep testing.

Without them, the plan below is used:

Each platform gets its own plan for each day: the posting window is split into
equal bands, one per post, and each post lands at a random minute inside its
band (keeping a gap from the band edges, so posts never bunch up). The plan is
seeded by the date and platform, so every run in a day sees the same plan and a
slot is posted at most once.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

MAX_PER_DAY = 10


@dataclass(frozen=True)
class Slot:
    slot_id: str      # "2026-12-14#2"
    when: datetime    # UTC


def _hm(v: str, default: str) -> time:
    """Reads "10:00", "10:00:00", "9:30 PM" and the like."""
    for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I:%M:%S %p", "%I %p"):
        try:
            return datetime.strptime((v or "").strip().upper(), fmt).time()
        except ValueError:
            continue
    return datetime.strptime(default, "%H:%M").time()


EXPLORE = 0.3          # share of posts placed anywhere in the window, to keep testing times
STEP_MIN = 5           # candidate times every 5 minutes, then a random 0-4 minutes on top
MAX_GAP = timedelta(minutes=75)


def day_plan(day: date, platform: str, per_day: int, tz: str = "America/New_York",
             window_start: str = "10:00", window_end: str = "22:00", weight=None,
             fixed: dict | None = None, not_before: datetime | None = None) -> list[Slot]:
    per_day = max(0, min(MAX_PER_DAY, per_day))
    if per_day == 0:
        return []
    if weight is not None or fixed:
        return learned_plan(day, platform, per_day, tz, window_start, window_end,
                            weight, fixed or {}, not_before)
    zone = ZoneInfo(tz)
    start = datetime.combine(day, _hm(window_start, "10:00"), zone)
    end = datetime.combine(day, _hm(window_end, "22:00"), zone)
    if end <= start:
        end += timedelta(days=1)
    rng = random.Random(f"{day.isoformat()}|{platform}")
    band = (end - start) / per_day
    margin = band * 0.15
    slots = []
    for i in range(per_day):
        lo = start + band * i + margin
        span = (band - margin * 2).total_seconds()
        when = lo + timedelta(seconds=rng.uniform(0, span))
        slots.append(Slot(f"{day.isoformat()}#{i + 1}", when.replace(second=0, microsecond=0)
                          .astimezone(timezone.utc)))
    return slots


def learned_plan(day: date, platform: str, per_day: int, tz: str, window_start: str,
                 window_end: str, weight, fixed: dict, not_before: datetime | None) -> list[Slot]:
    """Times for one account's day, weighted toward its best hours.

    weight(local datetime) -> how well that time of day has done (1 = typical).
    fixed: slot_id -> UTC time for slots already booked or posted; they keep their
    time and the rest are placed around them. not_before: open slots go no earlier.
    """
    zone = ZoneInfo(tz)
    start = datetime.combine(day, _hm(window_start, "10:00"), zone)
    end = datetime.combine(day, _hm(window_end, "22:00"), zone)
    if end <= start:
        end += timedelta(days=1)
    gap = min(MAX_GAP, (end - start) / (per_day * 2))
    rng = random.Random(f"{day.isoformat()}|{platform}|learned")
    prefix = day.isoformat() + "#"
    mine = {k: v for k, v in fixed.items() if k.startswith(prefix)}
    taken = [v.astimezone(zone) for v in mine.values()]
    cands = []
    t = start
    while t < end - timedelta(minutes=STEP_MIN - 1):
        cands.append(t)
        t += timedelta(minutes=STEP_MIN)
    if not_before is not None:
        later = [c for c in cands if c >= not_before.astimezone(zone)]
        cands = later  # a day already over gets no new slots
    out = [Slot(k, v) for k, v in mine.items()]
    for i in range(1, per_day + 1):
        sid = f"{prefix}{i}"
        if sid in mine:
            continue
        if not cands:
            break
        ok = [c for c in cands
              if all(abs(c - x) >= gap + timedelta(minutes=STEP_MIN) for x in taken)]
        if not ok:
            break  # no room left today without bunching posts together
        if weight is None or rng.random() < EXPLORE:
            pick = rng.choice(ok)
        else:
            ws = [max(0.0, float(weight(c))) for c in ok]
            pick = rng.choices(ok, weights=ws)[0] if sum(ws) > 0 else rng.choice(ok)
        pick = min(pick + timedelta(minutes=rng.randint(0, STEP_MIN - 1)), end)
        taken.append(pick)
        out.append(Slot(sid, pick.astimezone(timezone.utc)))
    return sorted(out, key=lambda s: s.when)


def due_slot(now: datetime, platform: str, per_day: int, posted: set[str],
             tz: str = "America/New_York", window_start: str = "10:00",
             window_end: str = "22:00", grace: timedelta = timedelta(hours=2)) -> Slot | None:
    """The earliest slot that has come due, hasn't posted, and isn't older than `grace`.

    A slot missed by more than `grace` (say the scheduler was down) is skipped
    rather than posted late, so missed posts never pile up into a burst.
    """
    local_today = now.astimezone(ZoneInfo(tz)).date()
    for day in (local_today - timedelta(days=1), local_today):
        for s in day_plan(day, platform, per_day, tz, window_start, window_end):
            if s.slot_id in posted:
                continue
            if s.when <= now <= s.when + grace:
                return s
    return None


def upcoming(now: datetime, platform: str, per_day: int, handled: set[str],
             tz: str = "America/New_York", window_start: str = "10:00",
             window_end: str = "22:00", ahead: timedelta = timedelta(hours=48),
             grace: timedelta = timedelta(hours=2), weight=None,
             fixed: dict | None = None) -> list[Slot]:
    """Every slot from `grace` ago to `ahead` from now that hasn't been handled, earliest first.

    Slots already due are posted straight away; later ones are handed to Upload-Post
    with their posting time, so posting doesn't depend on how often this runs.
    """
    local_today = now.astimezone(ZoneInfo(tz)).date()
    out = []
    for d in range(-1, ahead.days + 2):
        for s in day_plan(local_today + timedelta(days=d), platform, per_day, tz,
                          window_start, window_end, weight, fixed, now):
            if s.slot_id not in handled and now - grace <= s.when <= now + ahead:
                out.append(s)
    return sorted(out, key=lambda s: s.when)
