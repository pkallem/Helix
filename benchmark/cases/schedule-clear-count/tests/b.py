import schedule
from schedule.replace import replace_job


def test_replace():
    s = schedule.Scheduler()
    s.every().hour.do(print).tag("t")
    keep = s.every().hour.do(print).tag("keep")
    new = replace_job(s, "t", lambda s: s.every().day.do(print))
    assert s.get_jobs() == [keep, new] and "t" in new.tags
