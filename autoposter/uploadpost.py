"""Sends a finished video to Upload-Post, which posts it to TikTok, Instagram, YouTube or a Facebook Page."""
from __future__ import annotations

import os

import requests

API = "https://api.upload-post.com/api/upload"


def post(video_path: str, platform: str, caption: str, yt_title: str, yt_tags: list[str],
         idempotency_key: str, tiktok_privacy: str = "PUBLIC_TO_EVERYONE") -> dict:
    data: list[tuple[str, str]] = [
        ("user", os.environ["UPLOADPOST_USER"]),
        ("platform[]", platform),
        ("async_upload", "true"),
    ]
    if platform == "tiktok":
        data += [("title", caption), ("tiktok_title", caption), ("privacy_level", tiktok_privacy)]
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
        raise RuntimeError(f"Upload-Post {r.status_code}: {body}")
    return body
