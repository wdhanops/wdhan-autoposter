from datetime import datetime, timedelta, timezone

from autoposter import run, uploadpost

NOW = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.utc)
SETTINGS = {"platforms": "instagram,tiktok", "trial_reels_profile": "", "main_profile": "WD-HAN",
            "main_platforms": "tiktok,youtube", "main_posts_per_day": "1", "posts_per_day": "3",
            "schedule_ahead_hours": "48", "main_schedule_ahead_hours": "12",
            "tiktok_drafts": "tiktok, tiktok_main", "timezone": "America/New_York",
            "window_start": "8:00", "window_end": "23:30"}


def test_draft_platforms():
    assert run.draft_platforms(SETTINGS) == {"tiktok", "tiktok_main"}
    assert run.draft_platforms({"tiktok_drafts": "instagram, youtube_main"}) == set()
    assert run.draft_platforms({}) == set()


def test_drafts_are_made_when_due_not_booked_ahead():
    due = run.due_now(SETTINGS, [], 25, NOW, force=False)
    for p, s in due:
        if p in ("tiktok", "tiktok_main"):
            assert s.when <= NOW
    assert any(p == "instagram" and s.when > NOW + timedelta(hours=12) for p, s in due)


def test_draft_mode_sent(monkeypatch, tmp_path):
    sent = {}

    class R:
        status_code = 200
        headers = {"content-type": "application/json"}

        def json(self):
            return {"request_id": "r1"}

    def fake_post(url, headers, data, files, timeout):
        sent["data"] = data
        return R()

    monkeypatch.setattr(uploadpost.requests, "post", fake_post)
    monkeypatch.setenv("UPLOADPOST_API_KEY", "k")
    monkeypatch.setenv("UPLOADPOST_USER", "default")
    f = tmp_path / "v.mp4"
    f.write_bytes(b"x")
    uploadpost.post(str(f), "tiktok", "cap", "t", [], "key", draft=True)
    assert ("post_mode", "MEDIA_UPLOAD") in sent["data"]
    uploadpost.post(str(f), "tiktok", "cap", "t", [], "key")
    assert ("post_mode", "MEDIA_UPLOAD") not in sent["data"]
