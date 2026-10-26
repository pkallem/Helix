from jobforge.cron import enqueue_due, entries


def test_list_of_hours():
    assert entries("1,5 a:b") == [(1, "a:b"), (5, "a:b")]


def test_purge_twice_a_day(worker, ctx):
    for hour in (11, 23):
        ctx["outbox"] = [{"subject": "old", "sent": True}, {"subject": "new", "sent": False}]
        enqueue_due(worker, hour)
        worker.run_all()
        assert [m["subject"] for m in ctx["outbox"]] == ["new"]
