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


def test_removed_clips_switch_off(monkeypatch):
    class S:
        def __init__(self):
            self.cells, self.added = {}, []

        def rows(self, tab):
            return [["a", "a.mp4", "Lift Off", "Y"], ["gone", "g.mp4", "Lift Off", "Y"],
                    ["off", "o.mp4", "Lift Off", "N"]]

        def append(self, tab, rows):
            self.added += rows

        def set_cell(self, tab, a1, v):
            self.cells[a1] = v

    def lv(gs, fid):
        if fid == "root":
            return [{"id": "sub", "name": "Lift Off", "mimeType": "application/vnd.google-apps.folder"}]
        return [{"id": "a", "name": "a.mp4", "mimeType": "video/mp4"},
                {"id": "new", "name": "n.mp4", "mimeType": "video/mp4"}]

    monkeypatch.setattr(run.google_io, "list_videos", lv)
    sh = S()
    run.sync_clips(None, sh, "root", NOW)
    assert sh.cells == {"D3": "N (removed from Drive)"}
    assert [r[0] for r in sh.added] == ["new"]


def test_planned_drafts_come_due():
    class S:
        def __init__(self):
            self.log = []

        def append(self, tab, rows):
            self.log += rows

    sh = S()
    rows = []
    n = run.plan_drafts(sh, SETTINGS, rows, 25, NOW)
    assert n > 0
    # Read the planned rows back as the Log would give them.
    for r in sh.log:
        d = dict(zip(run.LOG_COLS, r))
        d["when"] = run.google_io.parse_time(d["time"])
        d["post_when"] = run.google_io.parse_time(d["post_at"])
        rows.append(d)
    first = min(rows, key=lambda r: r["post_when"])
    # Before its time: not due. Just after: due, at the planned time.
    before = run.due_now(SETTINGS, rows, 25, first["post_when"] - timedelta(minutes=30), False)
    assert (first["platform"], first["slot"]) not in [(p, s.slot_id) for p, s in before]
    after = run.due_now(SETTINGS, rows, 25, first["post_when"] + timedelta(minutes=20), False)
    hit = [s for p, s in after if (p, s.slot_id) == (first["platform"], first["slot"])]
    assert hit and hit[0].when == first["post_when"]
    # Planning again adds nothing new for the same slots.
    sh2 = S()
    run.plan_drafts(sh2, SETTINGS, rows, 25, NOW)
    assert not {(r[1], r[9]) for r in sh2.log} & {(r["platform"], r["slot"]) for r in rows}


def test_tiktok_own_posts_per_day_and_favor_platforms():
    s = dict(SETTINGS, tiktok_drafts="", main_platforms="", platforms="tiktok,instagram",
             tiktok_posts_per_day="5", posts_per_day="3", schedule_ahead_hours="72")
    due = run.due_now(s, [], 25, NOW, force=False)
    day = (NOW + timedelta(days=1)).astimezone(run.schedule.ZoneInfo("America/New_York")).date().isoformat()
    tk = [x for p, x in due if p == "tiktok" and x.slot_id.startswith(day)]
    ig = [x for p, x in due if p == "instagram" and x.slot_id.startswith(day)]
    assert len(tk) == 5 and len(ig) == 3
    assert run.favor_platforms({}) == {"instagram_trial"}
    assert run.favor_platforms({"favor_platforms": "instagram_trial, tiktok"}) == {"instagram_trial", "tiktok"}
