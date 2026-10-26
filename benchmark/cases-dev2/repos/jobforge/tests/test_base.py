from jobforge.cron import enqueue_due, entries


def test_worker(worker, ctx):
    worker.put("jobforge.tasks:heartbeat")
    worker.put("jobforge.tasks:heartbeat", bogus=1)
    worker.run_all()
    assert ctx["beats"] == 1 and len(worker.failed) == 1


def test_morning_digest(worker, ctx):
    enqueue_due(worker, 6)
    worker.run_all()
    assert [m["subject"] for m in ctx["outbox"]] == ["Digest"] and not worker.failed


def test_entries():
    assert entries("3 a:b # nightly\n\n") == [(3, "a:b")]
