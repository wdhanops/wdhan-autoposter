from datetime import datetime, timedelta, timezone

from autoposter import run

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)
SETTINGS = dict(run.DEFAULTS, platforms="instagram,youtube")


def row(platform, slot, status, job="", post_when=None):
    return {"platform": platform, "slot": slot, "status": status, "job_id": job,
            "post_when": post_when or NOW, "when": NOW}


def test_live_schedules_two_days_ahead_test_only_due_now():
    live = run.due_now(SETTINGS, [], 3, NOW, False, dry=False)
    assert len(live) > 4 and {p for p, _ in live} == {"instagram", "youtube"}
    assert [s.when for _, s in live] == sorted(s.when for _, s in live)
    assert run.due_now(SETTINGS, [], 3, NOW, False, dry=True) == []  # nothing due at 4 AM


def test_test_renders_dont_block_going_live():
    slot = run.due_now(SETTINGS, [], 3, NOW, False)[0][1].slot_id
    rows = [row("instagram", slot, "dry run")]
    assert slot not in run.done_slots(rows, "instagram", dry=False)
    assert slot in run.done_slots(rows, "instagram", dry=True)


def test_cancelled_slot_opens_again_and_pending_jobs():
    later = NOW + timedelta(hours=5)
    rows = [row("instagram", "2026-12-14#1", "scheduled", "j1", later),
            row("instagram", "2026-12-14#2", "scheduled", "j2", later),
            row("instagram", "2026-12-14#2", "cancelled", "j2", later)]
    assert run.done_slots(rows, "instagram") == {"2026-12-14#1"}
    assert [r["job_id"] for r in run.pending_jobs(rows, NOW)] == ["j1"]
    assert run.pending_jobs(rows, later + timedelta(minutes=1)) == []


def test_setup_failures_dont_use_up_a_slot():
    from autoposter.run import done_slots
    bad = "failed: Upload-Post 400: {'error_code': 'profile_not_found'}"
    rows = [{"platform": "youtube", "slot": "2026-12-13#1", "status": bad}] * 3
    assert done_slots(rows, "youtube") == set()
    rows.append({"platform": "youtube", "slot": "2026-12-13#1", "status": "failed: timeout"})
    rows.append({"platform": "youtube", "slot": "2026-12-13#1", "status": "failed: timeout"})
    assert done_slots(rows, "youtube") == {"2026-12-13#1"}


def test_trial_reels_get_their_own_slots_only_when_set_up():
    from datetime import datetime, timezone
    from autoposter.run import DEFAULTS, due_now, TRIAL
    s = dict(DEFAULTS, platforms="instagram,youtube", posts_per_day="3")
    now = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)
    off = due_now(s, [], 10, now, False)
    assert {p for p, _ in off} == {"instagram", "youtube"}
    s.update(trial_reels_profile="wdhan main", trial_reels_per_day="2")
    on = due_now(s, [], 10, now, False)
    assert sum(1 for p, _ in on if p == TRIAL) == 4  # 2 a day for two days
    assert sum(1 for p, _ in on if p == "instagram") == 6


def test_trial_reel_is_sent_as_instagram_with_share_mode(monkeypatch, tmp_path):
    from autoposter import uploadpost
    sent = {}

    class R:
        status_code = 200
        headers = {"content-type": "application/json"}

        def json(self):
            return {"success": True, "request_id": "r1"}

    def fake_post(url, headers, data, files, timeout):
        sent["data"] = data
        return R()
    monkeypatch.setattr(uploadpost.requests, "post", fake_post)
    monkeypatch.setenv("UPLOADPOST_API_KEY", "k")
    monkeypatch.setenv("UPLOADPOST_USER", "default")
    v = tmp_path / "v.mp4"
    v.write_bytes(b"x")
    uploadpost.post(str(v), uploadpost.TRIAL, "cap", "t", [], "key",
                    user="wdhan main", share_mode="never")
    d = dict(sent["data"])
    assert d["user"] == "wdhan main" and d["platform[]"] == "instagram"
    assert d["share_mode"] == "TRIAL_REELS_DONT_SHARE_TO_FOLLOWERS"


def _reel(platform, slot, status, when):
    return {"platform": platform, "slot": slot, "status": status, "post_when": when,
            "when": when, "clip_id": "c", "hook_id": "H1", "song": "Lift Off", "hook": "h",
            "caption": "cap", "cut": "0.0-20.0", "style": "Outline top"}


def test_stories_follow_upcoming_reels_once():
    from datetime import datetime, timedelta, timezone
    from autoposter.run import DEFAULTS, stories_due
    now = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    rows = [_reel("instagram", "2026-12-14#1", "scheduled", now + timedelta(hours=3)),
            _reel("facebook", "2026-12-14#1", "scheduled", now + timedelta(hours=4)),
            _reel("youtube", "2026-12-14#1", "scheduled", now + timedelta(hours=5)),
            _reel("instagram", "2026-12-13#3", "sent", now - timedelta(hours=10))]
    s = dict(DEFAULTS)
    assert stories_due(s, rows, now) == []  # off until the setting names platforms
    s["stories"] = "instagram,facebook"
    due = stories_due(s, rows, now)
    assert [(r["platform"], r["slot"]) for r in due] == [("instagram", "2026-12-14#1"),
                                                         ("facebook", "2026-12-14#1")]
    rows.append(_reel("instagram_story", "2026-12-14#1", "scheduled", now + timedelta(hours=3)))
    assert [r["platform"] for r in stories_due(s, rows, now)] == ["facebook"]


def test_story_is_sent_with_story_type(monkeypatch, tmp_path):
    from autoposter import uploadpost
    sent = []

    class R:
        status_code = 200
        headers = {"content-type": "application/json"}

        def json(self):
            return {"success": True, "request_id": "r1"}

    monkeypatch.setattr(uploadpost.requests, "post",
                        lambda url, headers, data, files, timeout: sent.append(dict(data)) or R())
    monkeypatch.setenv("UPLOADPOST_API_KEY", "k")
    monkeypatch.setenv("UPLOADPOST_USER", "default")
    v = tmp_path / "v.mp4"
    v.write_bytes(b"x")
    uploadpost.post(str(v), "instagram_story", "cap", "", [], "k1")
    uploadpost.post(str(v), "facebook_story", "cap", "", [], "k2")
    assert sent[0]["platform[]"] == "instagram" and sent[0]["media_type"] == "STORIES"
    assert sent[1]["platform[]"] == "facebook" and sent[1]["facebook_media_type"] == "STORIES"
