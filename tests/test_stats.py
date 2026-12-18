from datetime import datetime, timedelta, timezone

from autoposter import stats

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)


def log_row(hours_ago, platform, rid, clip="c1", hook="H001", text="Rock got loud again.",
            tags="#rockmusic #altrock #WDHAN", status="sent"):
    when = NOW - timedelta(hours=hours_ago)
    return {"time": when.strftime("%Y-%m-%dT%H:%M:%S%z"), "when": when, "platform": platform,
            "clip_id": clip, "hook_id": hook, "song": "Lift Off", "hook": text,
            "caption": f"Lift Off by WD-HAN. Full song out now.\n\n{tags}", "status": status,
            "request_id": rid, "slot": f"slot-{rid or 'dry'}-{hours_ago}"}


def test_tags_of_reads_last_paragraph_only():
    assert stats.tags_of("A #word in the line\n\n#one #two") == ["#one", "#two"]


def test_metrics_maps_each_platform():
    assert stats.metrics({"views": 10, "likes": 2, "saves": 1})["views"] == 10
    fb = stats.metrics({"reach": 50, "reactions": 4, "shares": 1})
    assert fb["views"] == 50 and fb["likes"] == 4
    assert stats.metrics({"views": 5, "favorites": 3})["saves"] == 3


def test_due_schedule():
    assert not stats.due(NOW - timedelta(hours=1), None, NOW)
    assert stats.due(NOW - timedelta(hours=3), None, NOW)
    assert not stats.due(NOW - timedelta(days=1), NOW - timedelta(hours=2), NOW)
    assert stats.due(NOW - timedelta(days=1), NOW - timedelta(hours=7), NOW)
    assert not stats.due(NOW - timedelta(days=10), NOW - timedelta(hours=7), NOW)
    assert not stats.due(NOW - timedelta(days=40), None, NOW)


def test_build_stats_skips_dry_runs_and_caps_calls():
    rows = [log_row(30, "instagram", "r1"), log_row(30, "youtube", "r2"),
            log_row(30, "instagram", "", status="dry run")]
    calls = []

    def reader(rid, p):
        calls.append(rid)
        return {"metrics": {"views": 100, "likes": 5}, "link": "https://x", "note": ""}
    out, n = stats.build_stats(rows, {}, {"c1": "First Verse.mp4"}, NOW, reader, max_calls=1)
    assert n == 1 and calls == ["r1"]
    assert len(out) == 2 and out[0]["views"] == 100 and out[0]["clip"] == "First Verse.mp4"
    assert out[0]["tags"] == "#rockmusic #altrock #WDHAN"


def test_scoreboard_scores_against_each_platform():
    rows = []
    for i, (p, v, clip) in enumerate([("instagram", 1000, "a"), ("instagram", 3000, "b"),
                                      ("youtube", 100, "a"), ("youtube", 300, "b")]):
        r = log_row(48, p, f"r{i}", clip=clip)
        rows.append({**r, "clip": clip, "tags": "#x", "views": v, "likes": v // 10,
                     "posted": r["time"]})
    rows.append({**log_row(2, "instagram", "new"), "clip": "a", "tags": "#x", "views": 1,
                 "posted": log_row(2, "instagram", "new")["time"]})
    board = stats.scoreboard(rows, NOW)
    body = board[3:]
    clips = [r for r in body if r[0] == "Clip"]
    assert [c[1] for c in clips] == ["b", "a"]          # b beats a on both platforms
    assert clips[0][5] == 150 and clips[1][5] == 50      # vs median 2000 and 200
    assert clips[0][3] == 2                              # the 2-hour-old post isn't scored
    tag = [r for r in body if r[0] == "Hashtag"][0]
    assert tag[1] == "#x" and tag[5] == 100 and tag[-1] == "early"


class FakeSheet:
    def __init__(self):
        self.tabs = {"Clips": [["c1", "First Verse.mp4", "Lift Off", "Y"]]}

    def rows(self, tab):
        return self.tabs.get(tab, [])[1:] if tab in ("Stats",) else self.tabs.get(tab, [])

    def write_table(self, tab, rows):
        self.tabs[tab] = rows


def test_refresh_writes_both_tabs(monkeypatch):
    monkeypatch.setenv("UPLOADPOST_API_KEY", "k")
    monkeypatch.setattr(stats, "fetch", lambda rid, p, key: {
        "metrics": {"views": 500, "likes": 20, "shares": 3}, "link": "", "note": ""})
    sheet = FakeSheet()
    stats.refresh(sheet, [log_row(30, "instagram", "r1"), log_row(30, "facebook", "r2")], NOW)
    assert len(sheet.tabs["Stats"]) == 3 and sheet.tabs["Stats"][0] == stats.STATS_COLS
    board = sheet.tabs["Scoreboard"]
    assert board[2][0] == "Type"
    kinds = {r[0] for r in board[3:] if r}
    assert {"Clip", "Hook", "Hashtag"} <= kinds and "Time" in kinds  # best posting times below
    # A second run straight after has nothing due and writes nothing new.
    sheet.tabs["Scoreboard"] = "untouched"
    stats.refresh(sheet, [log_row(30, "instagram", "r1"), log_row(30, "facebook", "r2")], NOW)
    assert sheet.tabs["Scoreboard"] == "untouched"


def test_refresh_does_nothing_in_dry_runs(monkeypatch):
    monkeypatch.setenv("UPLOADPOST_API_KEY", "k")
    sheet = FakeSheet()
    stats.refresh(sheet, [log_row(30, "instagram", "", status="dry run")], NOW)
    assert "Stats" not in sheet.tabs


def test_scheduled_post_is_looked_up_once_it_has_gone_out():
    r = log_row(30, "instagram", "")
    r.update(status="scheduled", job_id="job1", post_at=r["time"], post_when=r["when"])
    future = log_row(-5, "youtube", "")
    future.update(status="scheduled", job_id="job2", post_at=future["time"],
                  post_when=future["when"])
    looked = []

    def resolver(job, p):
        looked.append(job)
        return {"request_id": "req9", "link": "https://ig"}
    out, n = stats.build_stats([r, future], {}, {}, NOW,
                               lambda rid, p: {"metrics": {"views": 42}, "link": "", "note": ""},
                               resolver=resolver)
    assert looked == ["job1"] and n == 2
    got = {o["job_id"]: o for o in out}
    assert got["job1"]["request_id"] == "req9" and got["job1"]["views"] == 42
    assert got["job2"]["request_id"] == "" and "views" not in got["job2"]


def test_cancelled_post_is_left_out():
    r = log_row(30, "instagram", "")
    r.update(status="scheduled", job_id="job1")
    c = dict(r, status="cancelled")
    assert stats.live_posts([r, c]) == []
