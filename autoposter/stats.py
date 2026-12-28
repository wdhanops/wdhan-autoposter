"""Pulls each live post's numbers from Upload-Post and ranks clips, hooks and hashtags.

Runs on every check (about every 30 minutes) but only asks Upload-Post about posts
that are due a refresh: a post is first read 2 hours after posting, then every
6 hours for its first 3 days, then daily until it is 30 days old. Results go to
the Stats tab (one row per post) and the Scoreboard tab (rankings).

Views on different platforms aren't comparable, so each post is scored against a
typical post on its own platform: 100 means typical, 200 means twice the views.
Posts younger than a day aren't scored yet, because their views are still climbing.
"""
from __future__ import annotations

import os
import re
import statistics
from datetime import datetime, timedelta

import requests

API = "https://api.upload-post.com/api/uploadposts/post-analytics/{request_id}"
LIVE = ("sent", "posted", "scheduled")
FIRST_READ = timedelta(hours=2)
FAST_UNTIL, FAST_EVERY = timedelta(days=3), timedelta(hours=6)
SLOW_UNTIL, SLOW_EVERY = timedelta(days=30), timedelta(hours=24)
SCORE_AFTER = timedelta(hours=24)
MAX_CALLS = 60          # Upload-Post allows 100 live reads per 5 minutes
FIRM_POSTS = 5          # below this, a score is marked early

STATS_COLS = ["posted", "platform", "song", "clip", "clip_id", "hook_id", "hook", "tags",
              "views", "likes", "comments", "shares", "saves", "link", "updated", "request_id",
              "note", "slot", "job_id", "style", "grade"]
NUM = ("views", "likes", "comments", "shares", "saves")


def tags_of(caption: str) -> list[str]:
    """Hashtags the poster added: they sit in the caption's last paragraph."""
    last = (caption or "").strip().rsplit("\n\n", 1)[-1]
    return [t for t in re.findall(r"#\w+", last)]


def _first(m: dict, *keys) -> int | None:
    for k in keys:
        v = m.get(k)
        if isinstance(v, (int, float)):
            return int(v)
    return None


def metrics(m: dict) -> dict:
    """Puts each platform's numbers into the same five columns."""
    return {
        # Facebook Page posts report reach rather than views.
        "views": _first(m, "views", "plays", "video_views", "reach"),
        "likes": _first(m, "likes", "reactions"),
        "comments": _first(m, "comments"),
        "shares": _first(m, "shares"),
        "saves": _first(m, "saves", "favorites"),
    }


def fetch(request_id: str, platform: str, key: str) -> dict:
    """Returns {"metrics": {...}, "link": str, "note": str}. Raises on rate limit."""
    r = requests.get(API.format(request_id=request_id), params={"platform": platform},
                     headers={"Authorization": f"Apikey {key}"}, timeout=60)
    if r.status_code == 429:
        raise RuntimeError("rate limited")
    if r.status_code == 404:
        return {"metrics": {}, "link": "", "note": "not found yet"}
    r.raise_for_status()
    p = (r.json().get("platforms") or {}).get(platform) or {}
    note = p.get("post_metrics_error") or ("" if p.get("post_metrics") else "no numbers yet")
    return {"metrics": metrics(p.get("post_metrics") or {}), "link": p.get("post_url") or "",
            "note": str(note)[:200]}


def due(posted: datetime, updated: datetime | None, now: datetime) -> bool:
    age = now - posted
    if age < FIRST_READ or age > SLOW_UNTIL + SLOW_EVERY:
        return False
    if updated is None:
        return True
    every = FAST_EVERY if age <= FAST_UNTIL else SLOW_EVERY
    return now - updated >= every


def _int(v: str) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def live_posts(log_rows: list[dict]) -> list[dict]:
    """The latest Log row for each post, keeping ones that went out or are booked to."""
    latest = {}
    for r in log_rows:
        latest[(r.get("platform"), r.get("slot") or r.get("time"))] = r
    return [r for r in latest.values()
            if r.get("status") in LIVE and (r.get("request_id") or r.get("job_id"))]


def build_stats(log_rows: list[dict], old: dict[tuple, dict], clip_names: dict[str, str],
                now: datetime, reader, max_calls: int = MAX_CALLS,
                resolver=None) -> tuple[list[dict], int]:
    """Merges the Log with earlier Stats rows, reading due posts with reader(request_id, platform).

    A scheduled post only gets its request_id once it has gone out; resolver(job_id, platform)
    looks that up from Upload-Post's history."""
    out, calls = [], 0
    for r in live_posts(log_rows):
        k = (r["platform"], r.get("slot") or r["time"])
        when = r.get("post_when") or r["when"]
        row = dict(old.get(k) or {})
        row.update({"posted": r.get("post_at") or r["time"], "platform": r["platform"],
                    "song": r["song"], "clip": clip_names.get(r["clip_id"], r["clip_id"]),
                    "clip_id": r["clip_id"], "hook_id": r["hook_id"], "hook": r["hook"],
                    "tags": " ".join(tags_of(r["caption"])), "slot": k[1],
                    "job_id": r.get("job_id", ""), "style": r.get("style", ""),
                    "grade": r.get("grade", "")})
        row["request_id"] = r.get("request_id") or row.get("request_id", "")
        updated = _parse(row.get("updated", ""))
        if not row["request_id"]:
            # Scheduled: look it up once it should have gone out.
            if (resolver and calls < max_calls and now - when >= timedelta(minutes=30)
                    and due(when, updated, now)):
                calls += 1
                found = resolver(row["job_id"], r["platform"])
                row["request_id"] = found.get("request_id", "")
                row["link"] = found.get("link") or row.get("link", "")
                row["note"] = found.get("note", "")
                if not row["request_id"]:
                    row["updated"] = now.strftime("%Y-%m-%dT%H:%M:%S%z")
                    updated = _parse(row["updated"])
            if not row["request_id"]:
                out.append(row)
                continue
        if calls < max_calls and due(when, updated, now):
            calls += 1
            got = reader(row["request_id"], r["platform"])
            for name in NUM:
                v = got["metrics"].get(name)
                if v is not None:
                    row[name] = v
            row["link"] = got["link"] or row.get("link", "")
            row["note"] = got["note"]
            row["updated"] = now.strftime("%Y-%m-%dT%H:%M:%S%z")
        out.append(row)
    return out, calls


def _parse(v: str) -> datetime | None:
    try:
        return datetime.strptime(v, "%Y-%m-%dT%H:%M:%S%z")
    except (TypeError, ValueError):
        return None


GRADE_NAMES = {"none": "Original (no grade)", "moody": "Moody grade"}


def scoreboard(stats: list[dict], now: datetime, model=None) -> list[list]:
    """Rows for the Scoreboard tab: clips, then hooks, then hashtags, best first.
    With a performance model, each row also shows its last-7-days score and the
    poster's plan for it, and pairs the poster now avoids are listed at the end."""
    scored = []
    for s in stats:
        views, posted = _int(s.get("views")), _parse(s.get("posted", ""))
        if views is None or not posted or now - posted < SCORE_AFTER:
            continue
        scored.append((s, views))
    typical = {}
    for p in {s["platform"] for s, _ in scored}:
        vals = [v for s, v in scored if s["platform"] == p]
        typical[p] = max(statistics.median(vals), 1)

    groups: dict[tuple, list] = {}
    for s, views in scored:
        keys = [("Clip", s["clip"], s["song"]), ("Hook", s["hook"], "")]
        keys += [("Hashtag", t, "") for t in s.get("tags", "").split()]
        if s.get("style"):
            keys.append(("Look", s["style"], ""))
        if s.get("grade"):  # posts from before the grade test have none, so they're left out
            keys.append(("Grade", GRADE_NAMES.get(s["grade"], s["grade"]), ""))
        for k in keys:
            groups.setdefault(k, []).append((s, views))

    rows = []
    for (kind, name, song), items in groups.items():
        n = len(items)
        views = sum(v for _, v in items)
        score = round(100 * statistics.mean(v / typical[s["platform"]] for s, v in items))

        def per_k(*fields):
            total = sum(_int(s.get(f)) or 0 for s, _ in items for f in fields)
            return round(1000 * total / views, 1) if views else ""
        row = [kind, name, song, n, round(views / n), score, per_k("likes"),
               per_k("comments"), per_k("shares", "saves"),
               "early" if n < FIRM_POSTS else "firm"]
        if model is not None and kind in ("Look", "Grade"):
            row += ["", "Picked at random" if kind == "Look" else "Graded on the grade_share of posts"]
        elif model is not None:
            mk, key = {"Clip": ("clip", items[0][0].get("clip_id", "")),
                       "Hook": ("hook", items[0][0].get("hook_id", "")),
                       "Hashtag": ("tag", name)}[kind]
            week = model.recent_score(mk, key)
            row += ["" if week is None else week, model.call(mk, key)]
        rows.append(row)
    order = {"Grade": 0, "Clip": 1, "Hook": 2, "Look": 3, "Hashtag": 4}
    rows.sort(key=lambda r: (order[r[0]], -r[5], -r[3]))
    head = [f"Updated {now:%Y-%m-%d %H:%M} UTC from {len(scored)} posts at least a day old. "
            f"Score 100 = a typical post on its platform; 200 = twice the views. "
            f"Scores marked early rest on fewer than {FIRM_POSTS} posts."]
    cols = ["Type", "Name", "Song", "Posts", "Avg views", "Score", "Likes per 1k views",
            "Comments per 1k views", "Shares + saves per 1k views", "Confidence"]
    if model is None:
        return [head, [], cols] + rows
    head[0] += (" Last 7 days = the same score from posts judged this past week. "
                "Poster's plan = how often it will use this from now on; it learns again "
                "every run, recent weeks count most, and nothing is dropped for good.")
    cols += ["Last 7 days", "Poster's plan"]
    names = {s.get("clip_id"): s.get("clip") for s in stats}
    hooks = {s.get("hook_id"): s.get("hook") for s in stats}
    avoid = [["Pair to avoid", f"{names.get(c, c)} + {hooks.get(h, h)}", "", "", "", "", "",
              "", "", "", "", "Avoided: flopped together"] for c, h in model.avoided_pairs()]
    return [head, [], cols] + rows + avoid + time_rows(scored, typical, model)


ACCOUNT_NAMES = {"instagram": "Clips Instagram", "youtube": "Clips YouTube",
                 "facebook": "Clips Facebook", "tiktok": "Clips TikTok",
                 "instagram_trial": "Main Instagram trial reels", "tiktok_main": "Main TikTok",
                 "youtube_main": "Main YouTube", "facebook_main": "Main Facebook",
                 "instagram_main": "Main Instagram"}


def time_rows(scored: list, typical: dict, model) -> list[list]:
    """Best posting times: each account's two-hour blocks, best first."""
    from . import performance
    from zoneinfo import ZoneInfo
    zone = ZoneInfo(model.tz)
    groups: dict = {}
    for s, views in scored:
        p = s["platform"]
        posted = _parse(s.get("posted", ""))
        if p.endswith("_story") or not posted:
            continue
        groups.setdefault((p, performance.time_block(posted.astimezone(zone))), []).append(views)
    if not groups:
        return []
    out = [[], [f"Best posting times ({model.tz}). Each account is judged on its own, in "
                "two-hour blocks. About a third of posts still go to random times to keep "
                "testing; the rest lean toward the blocks marked Favored."],
           ["Type", "Account and time", "", "Posts", "Avg views", "Score", "", "", "", "",
            "Last 7 days", "Poster's plan"]]
    rows = []
    for (p, block), views in groups.items():
        score = round(100 * statistics.mean(v / typical[p] for v in views))
        week = model.recent_score("time", (p, block))
        rows.append(["Time", f"{ACCOUNT_NAMES.get(p, p)}, {performance.block_label(block)}",
                     "", len(views), round(sum(views) / len(views)), score, "", "", "", "",
                     "" if week is None else week, model.call("time", (p, block))])
    rows.sort(key=lambda r: (r[1].split(",")[0], -r[5]))
    return out + rows


def refresh(sheet, log_rows: list[dict], now: datetime, tz: str = "America/New_York") -> None:
    """Updates the Stats and Scoreboard tabs. Never stops a posting run."""
    key = os.environ.get("UPLOADPOST_API_KEY", "")
    if not key or not live_posts(log_rows):
        return
    old = {}
    for r in sheet.rows("Stats"):
        r = r + [""] * (len(STATS_COLS) - len(r))
        d = dict(zip(STATS_COLS, r))
        old[(d["platform"], d["slot"] or d["posted"])] = d
    clip_names = {r[0]: r[1] for r in sheet.rows("Clips") if len(r) > 1}

    def reader(rid, platform):
        try:
            from .uploadpost import api_platform
            return fetch(rid, api_platform(platform), key)
        except RuntimeError:
            raise
        except Exception as e:  # one bad read shouldn't stop the others
            return {"metrics": {}, "link": "", "note": f"read failed: {type(e).__name__}"}

    def resolver(job_id, platform):
        from . import uploadpost
        try:
            items = [i for i in uploadpost.history(job_id)
                     if i.get("platform") == uploadpost.api_platform(platform)]
        except RuntimeError:
            raise
        except Exception as e:
            return {"note": f"lookup failed: {type(e).__name__}"}
        ok = [i for i in items if i.get("success")]
        if ok:
            return {"request_id": ok[0].get("request_id") or "", "link": ok[0].get("post_url") or ""}
        if items:
            return {"note": str(items[0].get("error_message") or "didn't publish")[:200]}
        return {"note": "not published yet"}

    try:
        stats, calls = build_stats(log_rows, old, clip_names, now, reader, resolver=resolver)
    except RuntimeError as e:
        print(f"Stats: {e}; trying again next run.")
        return
    if not calls and len(stats) == len(old):
        return
    stats.sort(key=lambda d: d["posted"], reverse=True)
    sheet.write_table("Stats", [STATS_COLS] + [[d.get(c, "") for c in STATS_COLS] for d in stats])
    from . import performance
    cuts = {(r.get("platform"), r.get("slot")): r.get("cut", "") for r in log_rows if r.get("slot")}
    sheet.write_table("Scoreboard", scoreboard(stats, now, performance.build(stats, now, cuts, tz)))
    print(f"Stats: read {calls} posts, {len(stats)} on the Stats tab.")
