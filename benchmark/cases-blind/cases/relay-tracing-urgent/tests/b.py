from relay import Bus
from relay.tracing import install


def test_tracing():
    bus, seen = Bus(), []
    bus.subscribe("order", lambda m: seen.append(m.get("queued_at")))
    uninstall = install(clock=lambda: 42)
    try:
        bus.publish("order", {})
    finally:
        uninstall()
    bus.publish("order", {})
    bus.run()
    assert seen == [42, None]
