import schedule


def test_clear_counts():
    s = schedule.Scheduler()
    for tag in ("a", "a", "b"):
        s.every().hour.do(print).tag(tag)
    assert s.clear("a") == 2
    assert s.clear("zzz") == 0
    assert s.clear() == 1


def test_module_level():
    schedule.clear()
    schedule.every().hour.do(print)
    assert schedule.clear() == 1
