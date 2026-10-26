import schedule
from schedule.once import ensure_job


def test_ensure_job():
    s = schedule.Scheduler()
    first = ensure_job(s, "backup", lambda s: s.every().day.do(print))
    second = ensure_job(s, "backup", lambda s: s.every().day.do(print))
    other = ensure_job(s, "mail", lambda s: s.every().hour.do(print))
    assert first is second and "backup" in first.tags
    assert s.get_jobs() == [first, other]
