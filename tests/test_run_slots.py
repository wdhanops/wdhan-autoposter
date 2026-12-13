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
