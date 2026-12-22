"""Sends a finished video to Upload-Post, which posts it to TikTok, Instagram, YouTube or a Facebook Page."""
from __future__ import annotations

import os
from datetime import datetime, timezone

import requests

BASE = "https://api.upload-post.com/api"
API = f"{BASE}/upload"


# Trial reels on the band's main Instagram, sent through their own Upload-Post profile.
TRIAL = "instagram_trial"
SHARE_MODES = {
    "if liked": "TRIAL_REELS_SHARE_TO_FOLLOWERS_IF_LIKED",
    "never": "TRIAL_REELS_DONT_SHARE_TO_FOLLOWERS",
}


STORY = "_story"  # instagram_story / facebook_story: a reel also posted as a story
MAIN = "_main"    # tiktok_main / youtube_main: the band's main accounts, on the main profile


def api_platform(platform: str) -> str:
    """The platform name Upload-Post knows (trial reels and stories are Instagram or
    Facebook posts)."""
    if platform == TRIAL:
        return "instagram"
    for suffix in (STORY, MAIN):
        if platform.endswith(suffix):
            return platform[:-len(suffix)]
    return platform


class SetupError(RuntimeError):
    """Upload-Post refused the account itself (wrong profile name or API key), so
    every post would fail the same way until the setup is fixed."""


SETUP_CODES = ("profile_not_found", "invalid_api_key", "unauthorized")


def post(video_path: str, platform: str, caption: str, yt_title: str, yt_tags: list[str],
         idempotency_key: str, tiktok_privacy: str = "PUBLIC_TO_EVERYONE",
         scheduled_date: datetime | None = None, external_id: str = "",
         user: str = "", share_mode: str = "", draft: bool = False) -> dict:
    """Posts now, or at scheduled_date (UTC) when given. A scheduled post answers with a job_id.
    Trial reels go to `user` (the main account's profile) with an Instagram share_mode."""
    trial = platform == TRIAL
    story = platform.endswith(STORY)
    platform = api_platform(platform)
    data: list[tuple[str, str]] = [
        ("user", user or os.environ["UPLOADPOST_USER"]),
        ("platform[]", platform),
        ("async_upload", "true"),
    ]
    if trial:
        data.append(("share_mode", SHARE_MODES.get(share_mode.strip().lower(),
                                                   SHARE_MODES["if liked"])))
    if scheduled_date:
        data.append(("scheduled_date",
                     scheduled_date.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
    if external_id:
        data.append(("external_id", external_id))
    if platform == "tiktok":
        data += [("title", caption), ("tiktok_title", caption), ("privacy_level", tiktok_privacy)]
        if draft:
            # Lands in the account's TikTok drafts, to finish in the app (e.g. add the official sound).
            data.append(("post_mode", "MEDIA_UPLOAD"))
    elif platform == "instagram" and story:
        data += [("title", caption), ("media_type", "STORIES")]
    elif platform == "instagram":
        data += [("title", caption), ("instagram_description", caption), ("media_type", "REELS"),
                 ("share_to_feed", "true")]
    elif platform == "youtube":
        data += [("title", yt_title), ("youtube_title", yt_title), ("youtube_description", caption),
                 ("privacyStatus", "public"), ("selfDeclaredMadeForKids", "false"),
                 ("categoryId", "10")]
        data += [("tags[]", t) for t in yt_tags]
    elif platform == "facebook":
        # A vertical video sent to a Page is published as a Reel.
        data += [("title", caption), ("facebook_title", caption)]
        if story:
            data.append(("facebook_media_type", "STORIES"))
        if os.environ.get("FACEBOOK_PAGE_ID"):
            data.append(("facebook_page_id", os.environ["FACEBOOK_PAGE_ID"]))
    else:
        raise ValueError(f"unknown platform {platform}")
    headers = {"Authorization": f"Apikey {os.environ['UPLOADPOST_API_KEY']}",
               "Idempotency-Key": idempotency_key}
    with open(video_path, "rb") as f:
        r = requests.post(API, headers=headers, data=data,
                          files={"video": (os.path.basename(video_path), f, "video/mp4")},
                          timeout=600)
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {"text": r.text}
    if r.status_code >= 400:
        code = str(body.get("error_code", "")) if isinstance(body, dict) else ""
        if r.status_code in (401, 403) or code in SETUP_CODES:
            raise SetupError(f"Upload-Post {r.status_code}: {body}")
        raise RuntimeError(f"Upload-Post {r.status_code}: {body}")
    return body


def _headers() -> dict:
    return {"Authorization": f"Apikey {os.environ['UPLOADPOST_API_KEY']}"}


def status(request_id: str) -> dict:
    """Upload-Post's status for one async upload."""
    r = requests.get(f"{BASE}/uploadposts/status", headers=_headers(),
                     params={"request_id": request_id}, timeout=30)
    return r.json() if r.headers.get("content-type", "").startswith("application/json") else {
        "status": f"http {r.status_code}"}


def cancel(job_id: str) -> None:
    """Cancels a scheduled post that hasn't gone out yet."""
    r = requests.delete(f"{BASE}/uploadposts/schedule/{job_id}", headers=_headers(), timeout=60)
    if r.status_code not in (200, 204, 404):
        raise RuntimeError(f"Upload-Post {r.status_code}: {r.text[:200]}")


def history(job_id: str) -> list[dict]:
    """What a scheduled job published: one item per platform, with request_id and post_url."""
    r = requests.get(f"{BASE}/uploadposts/history", headers=_headers(),
                     params={"job_id": job_id, "limit": 10}, timeout=60)
    if r.status_code == 429:
        raise RuntimeError("rate limited")
    r.raise_for_status()
    j = r.json()
    return j.get("history") or j.get("items") or j.get("data") or j.get("uploads") or []


def accounts() -> dict[str, dict[str, str]]:
    """Each Upload-Post profile's connected platforms: {profile: {platform: "ok" or a problem}}."""
    r = requests.get(f"{BASE}/uploadposts/users", headers=_headers(), timeout=60)
    r.raise_for_status()
    out = {}
    for p in r.json().get("profiles") or []:
        conns = {}
        for plat, acct in (p.get("social_accounts") or {}).items():
            if not acct:
                conns[plat] = "not fully connected"
            elif isinstance(acct, dict) and acct.get("reauth_required"):
                conns[plat] = "needs reconnecting"
            else:
                conns[plat] = "ok"
        out[str(p.get("username"))] = conns
    return out
