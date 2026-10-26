import schedule
from schedule.replace import replace_job


def test_replace_then_count():
    s = schedule.Scheduler()
    replace_job(s, "t", lambda s: s.every().day.do(print))
    replace_job(s, "t", lambda s: s.every().day.do(print))
    assert s.clear("t") == 1
