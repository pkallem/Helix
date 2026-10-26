import pytest

import schedule
from schedule.once import ensure_job


def test_ensure_then_lookup():
    s = schedule.Scheduler()
    with pytest.raises(schedule.ScheduleValueError):
        s.get_jobs("x")
    job = ensure_job(s, "x", lambda s: s.every().minute.do(print))
    assert s.get_jobs("x") == [job]
