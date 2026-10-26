import datetime

import schedule
from schedule.monitor import overdue_jobs


def test_overdue():
    s = schedule.Scheduler()
    fine, late, later = (s.every().hour.do(print) for _ in range(3))
    now = datetime.datetime.now()
    late.next_run = now - datetime.timedelta(seconds=100)
    later.next_run = now - datetime.timedelta(seconds=500)
    assert list(overdue_jobs(s, 60)) == [later, late]
    assert list(overdue_jobs(s, 200)) == [later]
