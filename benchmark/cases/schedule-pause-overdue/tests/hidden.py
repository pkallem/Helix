import datetime

import schedule
from schedule.monitor import overdue_jobs


def test_paused_jobs_do_not_page_anyone():
    s = schedule.Scheduler()
    job = s.every().hour.do(print).tag("x")
    job.next_run = datetime.datetime.now() - datetime.timedelta(hours=1)
    s.pause("x")
    assert list(overdue_jobs(s, 60)) == []
    s.resume("x")
    assert list(overdue_jobs(s, 60)) == [job]
