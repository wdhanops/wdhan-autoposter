"""One scheduler tick: post anything that has come due, then stop.

The workflow runs this every 30 minutes. Each platform has its own plan of
posting times for the day (see schedule.py), so times shift from day to day and
differ between platforms. When a slot comes due, this picks a clip and hook,
plans a fresh cut and hook style, renders, checks the result, writes a caption,
posts, and logs it.

  python -m autoposter.run --check   only report whether anything is due
  python -m autoposter.run           post whatever is due
  POST_NOW=1                         post one video per platform right away

Environment:
  GOOGLE_SERVICE_ACCOUNT_JSON  service account key (JSON text)
  CONTROL_SHEET_ID             the "WD-HAN Auto-poster" Google Sheet
  CLIPS_FOLDER_ID              Drive folder holding one subfolder per song
  INTROS_FOLDER_ID             optional; Drive folder of short intro clips
  FONTS_FOLDER_ID              optional; Drive folder of font files for the Styles tab
  UPLOADPOST_API_KEY, UPLOADPOST_USER
  FACEBOOK_PAGE_ID             optional; only needed if more than one Page is connected
  ANTHROPIC_API_KEY            optional; without it captions use simple templates
  DRY_RUN                      "1" to render and log without posting
  OUTPUT_DIR                   optional; finished videos are copied here
"""
from __future__ import annotations

import hashlib
import os
import random
import shutil
import statistics
import sys
import tempfile
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from . import captions, google_io, performance, picker, render, schedule, stats

ALL_PLATFORMS = ("tiktok", "instagram", "youtube", "facebook")
DEFAULTS = {
    "paused": "no",
    "posts_per_day": "3",
    "platforms": "tiktok,instagram,youtube",
    "window_start": "10:00",
    "window_end": "22:00",
    "timezone": "America/New_York",
    "tiktok_privacy": "PUBLIC_TO_EVERYONE",
    "intro_share": "40",
    "hook_full_share": "60",
    "hook_min_seconds": "3.5",
    "hook_max_seconds": "6",
    "max_tags": "3",
    "song_mix": "",
    "schedule_ahead_hours": "48",
    "trial_reels_profile": "",
    "trial_reels_per_day": "3",
    "trial_reels_share": "if liked",
    "stories": "",
    "youtube_max_seconds": "0",
    "main_profile": "",
    "main_platforms": "",
    "main_posts_per_day": "1",
    "learn_from_results": "yes",
}
STORY = "_story"
STORY_PLATFORMS = ("instagram", "facebook")
TRIAL = "instagram_trial"  # trial reels on the main Instagram (see uploadpost.TRIAL)
MAIN = "_main"             # tiktok_main / youtube_main: the band's main accounts
MAIN_PLATFORMS = ("tiktok", "youtube", "instagram", "facebook")


def main_profile(settings: dict) -> str:
    """The Upload-Post profile holding the band's main accounts."""
    return (settings.get("main_profile", "").strip()
            or settings.get("trial_reels_profile", "").strip())


def on_main(platform: str) -> bool:
    return platform == TRIAL or platform.endswith(MAIN)


def api_name(platform: str) -> str:
    if platform == TRIAL:
        return "instagram"
    for suffix in (STORY, MAIN):
        if platform.endswith(suffix):
            return platform[:-len(suffix)]
    return platform
# Log tab columns
LOG_COLS = ["time", "platform", "clip_id", "hook_id", "song", "hook", "caption",
            "status", "request_id", "slot", "cut", "style", "intro", "job_id", "post_at",
            "grade"]
PLANNED = "planned"  # a draft's time, chosen ahead and kept, so it comes due at that time
DRAFT = "draft sent"  # sent to the account's TikTok drafts, to finish by hand in the app
LIVE_DONE = ("sent", "posted", "scheduled", DRAFT)
DONE = LIVE_DONE + ("dry run",)
SCHEDULE_AFTER = timedelta(minutes=20)  # slots further off than this go to Upload-Post's calendar


def yes(v: str) -> bool:
    return (v or "").strip().lower() in ("y", "yes", "true", "1", "on")


def load_settings(sheet) -> dict:
    s = dict(DEFAULTS)
    for row in sheet.rows("Settings"):
        if len(row) >= 2 and row[0].strip() and row[1].strip():
            s[row[0].strip().lower()] = row[1].strip()
    return s


def num(settings: dict, key: str) -> float:
    try:
        return float(settings[key])
    except (KeyError, ValueError):
        return float(DEFAULTS[key])


def sync_clips(gs, sheet, folder_id: str, now: datetime) -> None:
    """Add any new video in a song subfolder to the Clips tab, switched on, and switch off
    any clip that is no longer in the folders (deleted files can still be downloaded)."""
    existing = sheet.rows("Clips")
    known = {r[0] for r in existing if r}
    present, new_rows = set(), []
    listed_ok = True
    try:
        for sub in google_io.list_videos(gs, folder_id):
            if sub["mimeType"] != "application/vnd.google-apps.folder":
                continue
            for f in google_io.list_videos(gs, sub["id"]):
                if f["mimeType"].startswith("video/"):
                    present.add(f["id"])
                    if f["id"] not in known:
                        new_rows.append([f["id"], f["name"], sub["name"], "Y",
                                         now.strftime("%Y-%m-%d"), ""])
    except Exception as e:
        listed_ok = False
        print(f"Couldn't list the Clips folder: {type(e).__name__}")
    sheet.append("Clips", new_rows)
    if not listed_ok or not present:
        return  # never switch everything off over a listing problem
    for i, r in enumerate(existing, start=2):
        r = r + [""] * (4 - len(r))
        if r[0] and r[0] not in present and (not r[3].strip() or yes(r[3])):
            sheet.set_cell("Clips", f"D{i}", "N (removed from Drive)")
            print(f"Clip row {i} switched off: no longer in the Clips folder")


def sync_intros(gs, sheet, folder_id: str, now: datetime) -> None:
    """Add any new video in the Intros folder to the Intros tab, switched on."""
    known = {r[0] for r in sheet.rows("Intros") if r}
    new_rows = [[f["id"], f["name"], "Y", now.strftime("%Y-%m-%d"), "", ""]
                for f in google_io.list_videos(gs, folder_id)
                if f["mimeType"].startswith("video/") and f["id"] not in known]
    sheet.append("Intros", new_rows)


def load_intros(sheet) -> list[dict]:
    """Active intros: [{"id", "name", "song", "sound"}]. Song blank means any song."""
    out = []
    for r in sheet.rows("Intros"):
        r = r + [""] * (6 - len(r))
        if r[0] and (not r[2].strip() or yes(r[2])):
            out.append({"id": r[0], "name": r[1], "sound": r[4], "song": r[5].strip()})
    return out


def choose_intro(intros: list[dict], song: str, rows: list[dict], share: float,
                 rng: random.Random) -> dict | None:
    """Use an intro on about `share` percent of posts, rotating so the one used
    least recently comes up next."""
    fits = [i for i in intros if not i["song"] or i["song"].lower() in (song.lower(), "both")]
    if not fits or rng.uniform(0, 100) >= share:
        return None
    last = {}
    for r in rows:
        if r.get("intro") and r.get("when"):
            last[r["intro"]] = max(last.get(r["intro"], r["when"]), r["when"])
    oldest = min(last.get(i["id"], datetime.min.replace(tzinfo=timezone.utc)) for i in fits)
    pool = [i for i in fits if last.get(i["id"], datetime.min.replace(tzinfo=timezone.utc)) == oldest]
    return rng.choice(pool)


FONT_TYPES = (".ttf", ".otf")


def load_fonts(gs, folder_id: str, work: str) -> dict[str, str]:
    """Download the font files in the Fonts folder. Returns {lower-case name: path},
    keyed both with and without the extension."""
    from PIL import ImageFont
    fonts = {}
    for f in google_io.list_videos(gs, folder_id):
        name = f["name"]
        ext = os.path.splitext(name)[1].lower()
        if ext not in FONT_TYPES:
            continue
        path = os.path.join(work, f"font-{f['id']}{ext}")
        google_io.download(gs, f["id"], path)
        try:
            ImageFont.truetype(path, 40)
        except OSError:
            continue
        fonts[name.lower()] = path
        fonts[os.path.splitext(name)[0].lower()] = path
    return fonts


def effect_shares(settings: dict) -> dict[str, float]:
    """neon_share in Settings: percent of posts that use a neon look (blank = picked evenly)."""
    v = settings.get("neon_share", "").strip().rstrip("%")
    try:
        return {"neon": min(100.0, max(0.0, float(v)))} if v else {}
    except ValueError:
        return {}


def pick_grade(settings: dict, rng: random.Random) -> str:
    """The colour grade for one post: the grade setting (e.g. moody) on grade_share percent
    of posts, "none" on the rest, so the Scoreboard can compare the two."""
    name = settings.get("grade", "").strip().lower()
    if name not in render.GRADES:
        return "none"
    try:
        share = float(settings.get("grade_share", "50").strip().rstrip("%") or 50)
    except ValueError:
        share = 50.0
    return name if rng.uniform(0, 100) < share else "none"


def load_styles(sheet, fonts: dict[str, str]) -> list[render.Style]:
    """Active looks from the Styles tab. Problems go in its Notes column (K).
    With no usable rows, the built-in looks are used."""
    styles = []
    for i, r in enumerate(sheet.rows("Styles"), start=2):
        r = r + [""] * (12 - len(r))
        if not any(c.strip() for c in r[:10]):
            continue
        if r[1].strip() and not yes(r[1]):
            continue
        style, note = render.style_from_row(r[:10], fonts, effect=r[11])
        if note != r[10].strip():
            sheet.set_cell("Styles", f"K{i}", note)
        if style:
            styles.append(style)
    return styles


def load_hooks(sheet, font: str | None, styles: list | None = None) -> list[picker.Hook]:
    rows = sheet.rows("Hooks")
    used_ids = {r[0] for r in rows if r and r[0]}
    n = len(used_ids) + 1
    hooks = []
    for i, r in enumerate(rows, start=2):
        r = r + [""] * (6 - len(r))
        hook_id, text, song, active, added, notes = (r[0].strip(), r[1].strip(), r[2].strip(),
                                                     r[3], r[4], r[5])
        if not text:
            continue
        if not hook_id:
            while f"H{n:03d}" in used_ids:
                n += 1
            hook_id = f"H{n:03d}"
            used_ids.add(hook_id)
            sheet.set_cell("Hooks", f"A{i}", hook_id)
            if not added:
                added = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                sheet.set_cell("Hooks", f"E{i}", added)
        if active.strip() and not yes(active):
            continue
        fits = (any(render.hook_fits(text, style=st) for st in styles) if styles
                else bool(font) and render.hook_fits(text, font))
        if (font or styles) and not fits:
            if not notes.strip():
                sheet.set_cell("Hooks", f"F{i}", "Too long to fit on screen. Shorten it to use it.")
            continue
        hooks.append(picker.Hook(hook_id, text, song or "Both", google_io.parse_time(added)))
    return hooks


def load_clips(sheet) -> tuple[list[picker.Clip], dict[str, str]]:
    clips, notes = [], {}
    for r in sheet.rows("Clips"):
        r = r + [""] * (7 - len(r))
        if not r[0] or (r[3].strip() and not yes(r[3])):
            continue
        clips.append(picker.Clip(r[0], r[2], google_io.parse_time(r[4]), r[1], r[6].strip()))
        notes[r[0]] = r[5]
    return clips, notes


def load_tags(sheet) -> dict[str, list[str]]:
    tags: dict[str, list[str]] = {}
    for r in sheet.rows("Tags"):
        r = r + [""] * (3 - len(r))
        if r[1] and (not r[2].strip() or yes(r[2])):
            tags.setdefault(r[0].strip().lower() or "both", []).append(r[1])
    return tags


def load_log_rows(sheet) -> list[dict]:
    out = []
    for r in sheet.rows("Log"):
        r = r + [""] * (len(LOG_COLS) - len(r))
        row = dict(zip(LOG_COLS, r))
        row["when"] = google_io.parse_time(row["time"])
        # When the post goes out: its scheduled time, or when it was sent.
        row["post_when"] = google_io.parse_time(row["post_at"]) or row["when"]
        if row["when"]:
            out.append(row)
    return out


def setup_failure(status: str) -> bool:
    """A failure caused by the Upload-Post account setup, not by the post itself.
    These don't count toward giving up on a slot."""
    return any(m in status for m in ("profile_not_found", "invalid_api_key", "unauthorized",
                                       "Upload-Post 401", "Upload-Post 403"))


def done_slots(rows: list[dict], platform: str, dry: bool = False) -> set[str]:
    """Slots that posted or are scheduled, or failed twice (so a broken post isn't
    retried forever). Test renders only count while testing, so going live
    doesn't skip the slots a test already used. A cancelled slot is open again."""
    done, fails = set(), {}
    finished = DONE if dry else LIVE_DONE
    for r in rows:
        if r["platform"] != platform or not r["slot"]:
            continue
        st = r["status"]
        if st in finished or st.startswith("skipped"):
            done.add(r["slot"])
        elif st == "cancelled":
            done.discard(r["slot"])
            fails.pop(r["slot"], None)
        elif st.startswith("failed") and not setup_failure(st):
            fails[r["slot"]] = fails.get(r["slot"], 0) + 1
            if fails[r["slot"]] >= 2:
                done.add(r["slot"])
    return done


def current_rows(rows: list[dict]) -> list[dict]:
    """Each post's latest Log row, so a post that was booked and later cancelled
    (or re-picked) no longer counts as posted."""
    latest, loose = {}, []
    for r in rows:
        if r.get("slot"):
            latest[(r["platform"], r["slot"])] = r
        else:
            loose.append(r)
    return loose + list(latest.values())


def pending_jobs(rows: list[dict], now: datetime) -> list[dict]:
    """Scheduled posts that haven't gone out yet and weren't cancelled."""
    latest = {}
    for r in rows:
        if r["slot"]:
            latest[(r["platform"], r["slot"])] = r
    return [r for r in latest.values()
            if r["status"] == "scheduled" and r["job_id"] and r["post_when"] > now]


def per_day(settings: dict, n_clips: int, key: str = "posts_per_day") -> int:
    """Posts per platform per day: the setting, capped at 10, and at two per
    active clip so a small pool isn't stretched too thin."""
    want = int(num(settings, key))
    return max(0, min(want, schedule.MAX_PER_DAY, max(1, 2 * n_clips)))


def due_now(settings: dict, rows: list[dict], n_clips: int, now: datetime,
            force: bool, dry: bool = False, perf=None) -> list[tuple[str, schedule.Slot]]:
    """(platform, slot) pairs to make now, earliest first. Live, that's every open slot
    in the next schedule_ahead_hours; in a test, only slots due now (one per platform)."""
    platforms = [p.strip().lower() for p in settings["platforms"].split(",") if p.strip()]
    if settings.get("trial_reels_profile", "").strip():
        platforms.append(TRIAL)
    if main_profile(settings):
        platforms += [p.strip().lower() + MAIN for p in settings.get("main_platforms", "").split(",")
                      if p.strip().lower() in MAIN_PLATFORMS]
    if force:
        return [(p, schedule.Slot(f"manual-{now:%Y%m%dT%H%M}", now)) for p in platforms]
    ahead = timedelta(hours=0 if dry else max(0.0, num(settings, "schedule_ahead_hours")))
    due = []
    for p in platforms:
        key = ("trial_reels_per_day" if p == TRIAL else
               "main_posts_per_day" if p.endswith(MAIN) else
               f"{p}_posts_per_day" if settings.get(f"{p}_posts_per_day", "").strip()
               else "posts_per_day")
        n = per_day(settings, n_clips, key)
        done = done_slots(rows, p, dry)
        p_ahead = ahead
        if p.endswith(MAIN) and not dry and settings.get("main_schedule_ahead_hours", "").strip():
            # Booked less far ahead, so a main Instagram winner reaches these accounts sooner.
            p_ahead = min(ahead, timedelta(hours=max(1.0, num(settings, "main_schedule_ahead_hours"))))
        if p in draft_platforms(settings):
            p_ahead = timedelta(0)  # drafts arrive at their time, so they're made when due
        weight, fixed = None, None
        if perf is not None:
            # Times lean toward this account's best hours; booked slots keep their times.
            weight = perf.time_weight(p)
            fixed = {r["slot"]: r["post_when"] for r in rows
                     if r["platform"] == p and r.get("post_when")
                     and (r["slot"] in done or r["status"] == PLANNED)}
        slots = schedule.upcoming(now, p, n, done, settings["timezone"],
                                  settings["window_start"], settings["window_end"], p_ahead,
                                  weight=weight, fixed=fixed)
        due += [(p, s) for s in (slots[:1] if dry else slots)]
    return sorted(due, key=lambda ps: ps[1].when)


def stories_due(settings: dict, rows: list[dict], now: datetime) -> list[dict]:
    """Reels on the clips Instagram and Facebook that should also go out as a story
    and haven't yet. Only reels still to come (or just sent) get one."""
    want = [p.strip().lower() for p in settings.get("stories", "").split(",")
            if p.strip().lower() in STORY_PLATFORMS]
    out = []
    for p in want:
        done = done_slots(rows, p + STORY)
        latest = {}
        for r in rows:
            if r["platform"] == p and r["slot"] and not r["slot"].startswith("manual"):
                latest[r["slot"]] = r
        for slot, r in latest.items():
            if (r["status"] in LIVE_DONE and slot not in done and r["post_when"]
                    and r["post_when"] > now - timedelta(minutes=30)):
                out.append(r)
    return sorted(out, key=lambda r: r["post_when"])


def post_story(gs, sheet, reel: dict, styles, work, now, rows) -> str:
    """Posts a reel's video as a story at the reel's time. Uses the video this run just
    made for the reel; for a reel booked earlier, makes it again from the Log."""
    from . import uploadpost
    platform = reel["platform"] + STORY
    path = os.path.join(work, f"{reel['platform']}-{reel['slot'].replace('#', '-')}.mp4")
    if not os.path.exists(path):
        src = os.path.join(work, f"{reel['clip_id']}.src")
        if not os.path.exists(src):
            google_io.download(gs, reel["clip_id"], src)
        try:
            a, b = (float(x) for x in reel["cut"].split("-"))
        except ValueError:
            a, b = 0.0, render.duration(src)
        style = next((st for st in styles if st.name == reel["style"]), styles[0])
        p = render.Plan(a, b - a, style, None, grade=reel.get("grade", "") if
                        reel.get("grade", "") in render.GRADES else "")
        render.render(src, reel["hook"], path, p)
        if render.check_output(path, p.total):
            status = "skipped: story video failed its checks"
            return _log_story(sheet, reel, platform, status, "", "", now)
    when = max(now, reel["post_when"])
    later = when > now + SCHEDULE_AFTER
    tries = sum(1 for r in rows if r["platform"] == platform and r["slot"] == reel["slot"]
                and r["status"].startswith("failed"))
    key = hashlib.sha256(f"{reel['slot']}-{platform}-{tries}".encode()).hexdigest()[:32]
    request_id = job_id = ""
    try:
        resp = uploadpost.post(path, platform, reel["caption"], "", [], key,
                               scheduled_date=when if later else None,
                               external_id=f"{platform}-{reel['slot']}")
        request_id = str(resp.get("request_id") or "")
        job_id = str(resp.get("job_id") or "")
        status = "scheduled" if later else "sent"
        if later and not job_id:
            status = f"failed: no job_id in {str(resp)[:150]}"
    except uploadpost.SetupError:
        raise
    except Exception as e:
        status = f"failed: {str(e)[:200]}"
    return _log_story(sheet, reel, platform, status, request_id, job_id, now, when)


def _log_story(sheet, reel, platform, status, request_id, job_id, now, when=None) -> str:
    when = when or reel["post_when"]
    sheet.append("Log", [[now.strftime("%Y-%m-%dT%H:%M:%S%z"), platform, reel["clip_id"],
                          reel["hook_id"], reel["song"], reel["hook"], reel["caption"], status,
                          request_id, reel["slot"], reel["cut"], reel["style"], "", job_id,
                          when.strftime("%Y-%m-%dT%H:%M:%S%z"), reel.get("grade", "")]])
    print(f"{platform} {reel['slot']}: story of the reel -> {status}")
    return status


def plan_drafts(sheet, settings: dict, rows: list[dict], n_clips: int, now: datetime,
                perf=None) -> int:
    """Chooses the times of the next day's drafts once and writes them to the Log as
    'planned', so each comes due at its time (open slots are otherwise placed after
    'now' on every run and never come due)."""
    drafts = draft_platforms(settings)
    if not drafts:
        return 0
    plan = dict(settings, tiktok_drafts="")  # plan like ordinary booked posts
    planned = {(r["platform"], r["slot"]) for r in rows if r["status"] == PLANNED}
    new = []
    for p, s in due_now(plan, rows, n_clips, now, False, False, perf):
        if p in drafts and (p, s.slot_id) not in planned and s.when > now:
            new.append([now.strftime("%Y-%m-%dT%H:%M:%S%z"), p, "", "", "", "", "", PLANNED,
                        "", s.slot_id, "", "", "", "", s.when.strftime("%Y-%m-%dT%H:%M:%S%z")])
    sheet.append("Log", new)
    for r in new:
        print(f"Draft planned: {r[1]} {r[9]} at {r[14]}")
    return len(new)


def scene_days(settings, platform: str) -> float:
    """Days the same scene waits on this account (e.g. tiktok_scene_rest_days)."""
    settings = settings or {}
    try:
        return max(0.0, float(settings.get(f"{platform}_scene_rest_days", "") or 0))
    except ValueError:
        return 0.0


def scene_map(clips) -> dict[str, str]:
    return {c.clip_id: c.scene.strip().lower() for c in clips if c.scene.strip()}


def recheck_booked(sheet, settings: dict, rows: list[dict], clips, now: datetime) -> int:
    """Takes back booked posts that the current rules wouldn't allow: a slot past the
    account's posts a day, or a clip too close to an earlier post of the same scene,
    clip or hook on that account. The slot reopens and gets a fresh pick."""
    scenes = scene_map(clips)
    counted = [r for r in current_rows(rows)
               if r["status"] in LIVE_DONE and not r["platform"].endswith(STORY)]
    bad = []
    for r in sorted(pending_jobs(rows, now), key=lambda r: r["post_when"]):
        p = r["platform"]
        if p.endswith(STORY):
            continue
        key = ("trial_reels_per_day" if p == TRIAL else
               "main_posts_per_day" if p.endswith(MAIN) else
               f"{p}_posts_per_day" if settings.get(f"{p}_posts_per_day", "").strip()
               else "posts_per_day")
        try:
            n = int(r["slot"].rsplit("#", 1)[1])
        except (IndexError, ValueError):
            n = 0
        over = n > per_day(settings, len(clips), key)
        earlier = [picker.LogEntry(x["post_when"], x["platform"], x["clip_id"], x["hook_id"],
                                   x["song"]) for x in counted
                   if x["platform"] == p and x["post_when"] < r["post_when"]
                   and (x["platform"], x["slot"]) != (p, r["slot"]) and x not in bad]
        close = picker.too_close(p, r["clip_id"], r["hook_id"], earlier, r["post_when"],
                                 scenes, scene_days(settings, p))
        if over or close:
            bad.append(r)
    if bad:
        # Stories that go with a taken-back reel are taken back too.
        reels = {(r["platform"], r["slot"]) for r in bad}
        bad += [r for r in pending_jobs(rows, now) if r["platform"].endswith(STORY)
                and (r["platform"][:-len(STORY)], r["slot"]) in reels]
        cancel_pending(sheet, bad, now, why="too close to an earlier post or over the day's count")
    return len(bad)


def favor_platforms(settings: dict) -> set[str]:
    """Accounts where trial_favor applies (main Instagram trial reels unless set)."""
    text = settings.get("favor_platforms", "").strip()
    return {p.strip().lower() for p in text.split(",") if p.strip()} if text else {TRIAL}


def draft_platforms(settings: dict) -> set[str]:
    """TikTok accounts (tiktok, tiktok_main) whose posts go to drafts instead of posting."""
    return {p.strip().lower() for p in settings.get("tiktok_drafts", "").split(",")
            if p.strip().lower() in ("tiktok", "tiktok" + MAIN)}


def cancel_pending(sheet, rows: list[dict], now: datetime, only: set[str] | None = None,
                   why: str = "paused") -> None:
    """Takes scheduled posts back out of Upload-Post's calendar (all, or only these accounts)."""
    if not os.environ.get("UPLOADPOST_API_KEY"):
        return
    from . import uploadpost
    for r in pending_jobs(rows, now):
        if only is not None and r["platform"] not in only:
            continue
        try:
            uploadpost.cancel(r["job_id"])
        except Exception as e:
            print(f"Couldn't cancel {r['platform']} {r['slot']}: {e}")
            continue
        sheet.append("Log", [[now.strftime("%Y-%m-%dT%H:%M:%S%z"), r["platform"], r["clip_id"],
                              r["hook_id"], r["song"], r["hook"], r["caption"], "cancelled",
                              "", r["slot"], r["cut"], r["style"], r["intro"], r["job_id"],
                              r["post_at"], r.get("grade", "")]])
        print(f"Cancelled {r['platform']} {r['slot']} ({why})")
        r["status"] = "cancelled"


def _clean(text, limit: int = 200) -> str:
    """Status text without links or handles, since run logs are public."""
    import re
    t = re.sub(r"https?://\S+", "[link]", str(text or ""))
    t = re.sub(r"[\w.+-]+@[\w.-]+", "[email]", t)
    return re.sub(r"@[\w.]+", "@[account]", t)[:limit]


def print_draft_status(rows: list[dict], now: datetime) -> None:
    """What Upload-Post says happened to the TikTok drafts sent in the last two days."""
    if not os.environ.get("UPLOADPOST_API_KEY"):
        return
    from . import uploadpost
    for r in rows:
        if r["status"] != DRAFT or not r["request_id"] or now - r["when"] > timedelta(hours=48):
            continue
        try:
            st = uploadpost.status(r["request_id"])
        except Exception as e:
            print(f"Draft {r['platform']} {r['slot']}: status check failed ({type(e).__name__})")
            continue
        parts = [f"status {st.get('status')}"]
        for res in st.get("results") or []:
            parts.append(f"{res.get('platform')}: success={res.get('success')} "
                         f"{res.get('error_code') or ''} {_clean(res.get('message'))}".strip())
            extra = {k: v for k, v in res.items()
                     if k not in ("platform", "success", "message", "error_code", "user_email",
                                  "profile_username", "upload_timestamp", "media_type")
                     and "email" not in k and "user" not in k}
            if extra:
                parts.append("details: " + _clean(extra, 600))
        if st.get("warnings"):
            parts.append(f"warnings: {_clean(st.get('warnings'))}")
        if st.get("message"):
            parts.append(_clean(st.get("message")))
        print(f"Draft {r['platform']} {r['slot']}: " + " | ".join(parts))


def print_accounts() -> None:
    """Lists what each Upload-Post profile has connected, so a new account can be checked."""
    if not os.environ.get("UPLOADPOST_API_KEY"):
        return
    try:
        from . import uploadpost
        for prof, conns in uploadpost.accounts().items():
            print(f"Upload-Post profile {prof}: " +
                  (", ".join(f"{k} ({v})" for k, v in sorted(conns.items())) or "nothing connected"))
    except Exception as e:
        print(f"Couldn't list Upload-Post accounts: {type(e).__name__}")


def load_performance(sheet, rows: list[dict], now: datetime, tz: str = "America/New_York"):
    """What's working so far, from the Stats tab. None if it can't be read."""
    try:
        cols = stats.STATS_COLS
        st = [dict(zip(cols, r + [""] * (len(cols) - len(r)))) for r in sheet.rows("Stats")]
        cuts = {(r["platform"], r["slot"]): r["cut"] for r in rows if r["slot"]}
        return performance.build(st, now, cuts, tz)
    except Exception as e:  # learning must never stop posting
        print(f"Results not used this run: {type(e).__name__}: {e}")
        return None


WINNER_WINDOW = timedelta(hours=72)   # a main Instagram trial reel this recent can be sent on
WINNER_TIMES = 3.0                    # ...if it has this many times the account's usual views
WINNER_MIN_VIEWS = 200
WINNER_MEDIAN_DAYS = 14


def trial_winners(sheet, now: datetime) -> list[tuple[str, str, int]]:
    """Main Instagram trial reels that took off: (clip_id, hook_id, views), most views first.
    Same bar as the take-off alert: 3x the account's median views over the last 14 days
    and at least 200 views, posted in the last 72 hours."""
    try:
        cols = stats.STATS_COLS
        st = [dict(zip(cols, r + [""] * (len(cols) - len(r)))) for r in sheet.rows("Stats")]
    except Exception as e:  # never stop posting over this
        print(f"Winners not checked this run: {type(e).__name__}")
        return []
    trial = []
    for s in st:
        if s["platform"] != TRIAL:
            continue
        views, posted = performance._int(s["views"]), performance._parse(s["posted"])
        if views is not None and posted:
            trial.append((s, views, posted))
    recent = [v for _, v, t in trial if now - t <= timedelta(days=WINNER_MEDIAN_DAYS)]
    if not recent:
        return []
    bar = max(WINNER_MIN_VIEWS, WINNER_TIMES * statistics.median(recent))
    out = [(s["clip_id"], s["hook_id"], v) for s, v, t in trial
           if v >= bar and now - t <= WINNER_WINDOW and s["clip_id"] and s["hook_id"]]
    return sorted(out, key=lambda x: -x[2])


def winner_for(platform: str, winners, clips, hooks, log, when: datetime, settings=None):
    """The best recent trial winner this main account hasn't posted yet, if it's allowed."""
    by_clip = {c.clip_id: c for c in clips}
    by_hook = {h.hook_id: h for h in hooks}
    for clip_id, hook_id, _ in winners:
        c, h = by_clip.get(clip_id), by_hook.get(hook_id)
        if not c or not h:
            continue
        if any(e.platform == platform and (e.clip_id, e.hook_id) == (clip_id, hook_id)
               for e in log):
            continue  # already sent here
        if picker.too_close(platform, clip_id, hook_id, log, when, scene_map(clips),
                            scene_days(settings, platform)):
            continue
        return c, h
    return None


def write_output(name: str, value: str) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a") as f:
            f.write(f"{name}={value}\n")


def main(argv: list[str]) -> int:
    now = datetime.now(timezone.utc)
    check_only = "--check" in argv
    dry = yes(os.environ.get("DRY_RUN", ""))
    force = yes(os.environ.get("POST_NOW", ""))
    gs = google_io.session()
    sheet = google_io.Sheet(gs, os.environ["CONTROL_SHEET_ID"])
    settings = load_settings(sheet)
    if check_only:
        # Post numbers keep updating even while posting is paused.
        try:
            stats.refresh(sheet, load_log_rows(sheet), now, settings["timezone"])
        except Exception as e:  # stats must never stop posting
            print(f"Stats skipped: {type(e).__name__}: {e}")
    if yes(settings["paused"]):
        if not dry:
            try:
                cancel_pending(sheet, load_log_rows(sheet), now)
            except Exception as e:
                print(f"Cancelling scheduled posts failed: {e}")
        print("Paused in the Settings tab; nothing posted.")
        write_output("due", "false")
        return 0

    rows = load_log_rows(sheet)
    drafts = draft_platforms(settings)
    if drafts and not dry:
        # Posts booked earlier on these accounts would publish directly, so take them back.
        try:
            cancel_pending(sheet, rows, now, only=drafts, why="moved to drafts")
            rows = load_log_rows(sheet)
        except Exception as e:
            print(f"Cancelling booked TikTok posts failed: {type(e).__name__}")
    if not dry:
        # Booked posts that the current rules wouldn't allow are taken back and re-picked.
        try:
            if recheck_booked(sheet, settings, rows, load_clips(sheet)[0], now):
                rows = load_log_rows(sheet)
        except Exception as e:
            print(f"Rechecking booked posts failed: {type(e).__name__}: {e}")
    if not dry:
        # Stories booked for an account whose stories are now switched off are taken back.
        want = {x.strip().lower() + STORY for x in settings.get("stories", "").split(",") if x.strip()}
        stale = [r for r in pending_jobs(rows, now)
                 if r["platform"].endswith(STORY) and r["platform"] not in want]
        if stale:
            try:
                cancel_pending(sheet, stale, now, why="stories switched off")
                rows = load_log_rows(sheet)
            except Exception as e:
                print(f"Cancelling booked stories failed: {type(e).__name__}")
    learn = yes(settings.get("learn_from_results", "yes"))
    perf = load_performance(sheet, rows, now, settings["timezone"]) if learn else None
    if drafts and not dry:
        try:
            n_clips = len(load_clips(sheet)[0])
            if plan_drafts(sheet, settings, rows, n_clips, now, perf):
                rows = load_log_rows(sheet)
        except Exception as e:  # never stop posting over this
            print(f"Planning TikTok drafts failed: {type(e).__name__}: {e}")
    if check_only:
        print_accounts()
        print_draft_status(rows, now)
        clips, _ = load_clips(sheet)
        due = due_now(settings, rows, len(clips), now, force, dry, perf)
        stories = [] if dry else stories_due(settings, rows, now)
        print("Due:", ", ".join(f"{p} {s.slot_id}" for p, s in due) or "nothing")
        if stories:
            print("Stories due:", ", ".join(f"{r['platform']} {r['slot']}" for r in stories))
        write_output("due", "true" if due or stories else "false")
        return 0

    sync_clips(gs, sheet, os.environ["CLIPS_FOLDER_ID"], now)
    if not dry:
        # Posts already booked with a clip that's now switched off are taken back.
        active = {c.clip_id for c in load_clips(sheet)[0]}
        off = [r for r in pending_jobs(rows, now) if r["clip_id"] and r["clip_id"] not in active]
        if off:
            try:
                cancel_pending(sheet, off, now, why="clip switched off")
                rows = load_log_rows(sheet)
            except Exception as e:
                print(f"Cancelling posts of switched-off clips failed: {type(e).__name__}")
    intros = []
    if os.environ.get("INTROS_FOLDER_ID"):
        sync_intros(gs, sheet, os.environ["INTROS_FOLDER_ID"], now)
        intros = load_intros(sheet)
    font = render.find_font()
    clips, clip_notes = load_clips(sheet)
    due = due_now(settings, rows, len(clips), now, force, dry, perf)
    if not due and (dry or not stories_due(settings, rows, now)):
        print("Nothing due.")
        return 0

    counted = DONE if dry else LIVE_DONE
    log = [picker.LogEntry(r["post_when"], r["platform"], r["clip_id"], r["hook_id"], r["song"])
           for r in current_rows(rows)
           if r["status"] in counted and not r["platform"].endswith(STORY)]
    rng = random.Random()
    out_dir = os.environ.get("OUTPUT_DIR")
    failures = 0
    with tempfile.TemporaryDirectory() as work:
        fonts = (load_fonts(gs, os.environ["FONTS_FOLDER_ID"], work)
                 if os.environ.get("FONTS_FOLDER_ID") else {})
        styles = load_styles(sheet, fonts) or list(render.STYLES)
        hooks = load_hooks(sheet, font, styles)
        tags = load_tags(sheet)
        winners = trial_winners(sheet, now) if any(p.endswith(MAIN) for p, _ in due) else []
        if winners:
            print(f"Main Instagram winners to send on: {len(winners)}")
        favor = picker.favor_weights(clips, picker.parse_favor(settings.get("trial_favor", "")))
        # The clips accounts share one Upload-Post profile and trial reels use another,
        # so a setup problem on one doesn't stop the other.
        blocked = set()
        for platform, slot in due:
            group = "main" if on_main(platform) else "clips"
            if group in blocked:
                continue
            try:
                result = post_one(gs, sheet, platform, slot, clips, clip_notes, hooks, tags, log,
                                  rows, settings, rng, work, now, dry, out_dir, intros, styles,
                                  perf, winners, favor)
            except Exception as e:
                if type(e).__name__ != "SetupError":
                    raise
                who = "main accounts profile" if group == "main" else "clips profile"
                print(f"Stopped posting to the {who}: Upload-Post refused its setup. {e}")
                blocked.add(group)
                failures += 1
                continue
            failures += result.startswith("failed")
        # Stories of the reels, read back from the Log so this run's reels are included.
        if not dry and "clips" not in blocked:
            rows = load_log_rows(sheet)
            for reel in stories_due(settings, rows, now):
                try:
                    result = post_story(gs, sheet, reel, styles, work, now, rows)
                except Exception as e:
                    if type(e).__name__ != "SetupError":
                        raise
                    print(f"Stopped stories: Upload-Post refused the clips profile. {e}")
                    failures += 1
                    break
                failures += result.startswith("failed")
    return 1 if failures else 0


def post_one(gs, sheet, platform, slot, clips, clip_notes, hooks, tags, log, rows, settings,
             rng, work, now, dry, out_dir, intros=(), styles=None, perf=None,
             winners=(), favor=None) -> str:
    post_at = max(now, slot.when)
    choice = None
    if platform.endswith(MAIN) and winners:
        choice = winner_for(platform, winners, clips, hooks, log, post_at, settings)
        if choice:
            print(f"{platform}: sending on a main Instagram winner")
    if not choice:
        choice = picker.pick(platform, clips, hooks, log, now=post_at, rng=rng,
                             mix=picker.parse_mix(settings.get("song_mix", "")) or None, perf=perf,
                             favor=favor if platform in favor_platforms(settings) else None,
                             scene_days=scene_days(settings, platform))
    if not choice:
        print(f"{platform}: no clip and hook pair available")
        return "skipped"
    clip, hook = choice
    src = os.path.join(work, f"{clip.clip_id}.src")
    if not os.path.exists(src):
        google_io.download(gs, clip.clip_id, src)
    # YouTube blocks Shorts over a minute that carry a music claim, so skip longer clips there.
    cap_s = num(settings, "youtube_max_seconds") if api_name(platform) == "youtube" else 0
    if cap_s and render.duration(src) > cap_s + 0.5:
        shorter = [c for c in clips if c.clip_id != clip.clip_id]
        print(f"youtube: clip {clip.clip_id} is over {cap_s:g}s, picking another")
        return post_one(gs, sheet, platform, slot, shorter, clip_notes, hooks, tags, log, rows,
                        settings, rng, work, now, dry, out_dir, intros, styles, perf, winners, favor)
    # This platform's last hook style, to steer away from.
    last_style = None
    for r in rows:
        if r["platform"] == platform and r["style"]:
            last_style = r["style"]
    intro_row = choose_intro(list(intros), clip.song, rows, num(settings, "intro_share"), rng)
    intro = None
    if intro_row:
        ipath = os.path.join(work, f"intro-{intro_row['id']}.src")
        if not os.path.exists(ipath):
            google_io.download(gs, intro_row["id"], ipath)
        intro = render.make_intro(ipath, intro_row["sound"])
    out = os.path.join(work, f"{platform}-{slot.slot_id.replace('#', '-')}.mp4")
    problems = ["not rendered"]
    p = None
    grade = pick_grade(settings, rng)
    for _ in range(2):  # one retry with a different look if the first fails the checks
        fitting = [st for st in (styles or render.STYLES) if render.hook_fits(hook.text, style=st)]
        p = render.plan(src, last_style, rng, intro,
                        fitting or None, num(settings, "hook_full_share"),
                        num(settings, "hook_min_seconds"), num(settings, "hook_max_seconds"),
                        effect_share=effect_shares(settings))
        p = replace(p, grade="" if grade == "none" else grade)
        render.render(src, hook.text, out, p)
        problems = render.check_output(out, p.total)
        if not problems:
            break
    song_tags = tags.get(clip.song.lower(), []) + tags.get("both", [])
    cap = captions.build(clip.song, hook.text, api_name(platform), song_tags,
                         clip_notes.get(clip.clip_id, ""), rng, int(num(settings, "max_tags")),
                         tag_weight=perf.tag if perf is not None else None)
    status, request_id, job_id = "dry run", "", ""
    if problems:
        status = "skipped: " + "; ".join(problems)
    elif not dry:
        from . import uploadpost
        # A new key per attempt, so a retry after a failure isn't answered from the old one.
        tries = sum(1 for r in rows if r["platform"] == platform and r["slot"] == slot.slot_id
                    and r["status"].startswith("failed"))
        key = hashlib.sha256(f"{slot.slot_id}-{platform}-{tries}".encode()).hexdigest()[:32]
        draft = platform in draft_platforms(settings)
        later = slot.when > now + SCHEDULE_AFTER and not draft
        try:
            resp = uploadpost.post(out, platform, cap["caption"], cap["youtube_title"],
                                   cap["youtube_tags"], key, settings["tiktok_privacy"],
                                   scheduled_date=slot.when if later else None,
                                   external_id=f"{platform}-{slot.slot_id}", draft=draft,
                                   **({"user": settings["trial_reels_profile"].strip(),
                                       "share_mode": settings.get("trial_reels_share", "")}
                                      if platform == TRIAL else
                                      {"user": main_profile(settings)} if platform.endswith(MAIN)
                                      else {}))
            request_id = str(resp.get("request_id") or "")
            job_id = str(resp.get("job_id") or "")
            status = "scheduled" if later else DRAFT if draft else "sent"
            if later and not job_id:
                status = f"failed: no job_id in {str(resp)[:150]}"
        except uploadpost.SetupError:
            raise  # every post would fail the same way, so stop the run
        except Exception as e:  # keep going with the other platforms
            status = f"failed: {str(e)[:200]}"
    if out_dir and os.path.exists(out):
        os.makedirs(out_dir, exist_ok=True)
        shutil.copy(out, out_dir)
    cut = f"{p.start:.1f}-{p.start + p.length:.1f}" if p else ""
    sheet.append("Log", [[now.strftime("%Y-%m-%dT%H:%M:%S%z"), platform, clip.clip_id,
                          hook.hook_id, clip.song, hook.text, cap["caption"], status,
                          request_id, slot.slot_id, cut, p.style.name if p else "",
                          intro_row["id"] if intro_row else "", job_id,
                          post_at.strftime("%Y-%m-%dT%H:%M:%S%z"), grade]])
    if status in DONE:
        log.append(picker.LogEntry(post_at, platform, clip.clip_id, hook.hook_id, clip.song))
    rows.append({"when": now, "post_when": post_at, "intro": intro_row["id"] if intro_row else "",
                 "platform": platform, "clip_id": clip.clip_id, "cut": cut,
                 "style": p.style.name if p else "", "slot": slot.slot_id, "status": status,
                 "grade": grade})
    print(f"{platform} {slot.slot_id}: {clip.song} / {hook.hook_id} / {p.describe() if p else ''}"
          f" -> {status}")
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
