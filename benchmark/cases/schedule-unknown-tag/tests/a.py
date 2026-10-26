import pytest

import schedule


def test_unknown_tag():
    s = schedule.Scheduler()
    assert s.get_jobs() == []
    job = s.every().hour.do(print).tag("a")
    assert s.get_jobs("a") == [job]
    with pytest.raises(schedule.ScheduleValueError):
        s.get_jobs("b")
    assert s.get_next_run("b") is None
    assert s.get_next_run("a") == job.next_run
