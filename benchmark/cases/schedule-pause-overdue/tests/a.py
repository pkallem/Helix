import datetime

import schedule


def test_pause_and_resume():
    s, runs = schedule.Scheduler(), []
    job = s.every().minute.do(runs.append, 1).tag("a")
    other = s.every().minute.do(runs.append, 2).tag("b")
    past = datetime.datetime.now() - datetime.timedelta(minutes=5)
    job.next_run = other.next_run = past
    s.pause("a")
    s.run_pending()
    assert runs == [2] and job in s.get_jobs()
    s.resume("a")
    s.run_pending()
    assert runs == [2, 1]
