import pluggy

hookspec = pluggy.HookspecMarker("example")
hookimpl = pluggy.HookimplMarker("example")


class Spec:
    @hookspec
    def collect(self, arg):
        """Collect something."""


class Plain:
    @hookimpl
    def collect(self, arg):
        return arg


class Early:
    @hookimpl(tryfirst=True)
    def collect(self, arg):
        return arg


def _manager():
    pm = pluggy.PluginManager("example")
    pm.add_hookspecs(Spec)
    pm.register(Early(), name="early")
    pm.register(Plain(), name="one")
    pm.register(Plain(), name="two")
    return pm


def test_plugins_are_recorded_in_call_order():
    pm = _manager()
    calls, undo = pm.record_hookcalls()
    pm.hook.collect(arg=1)
    assert calls == [("collect", ["early", "two", "one"])]
    undo()
    pm.hook.collect(arg=1)
    assert len(calls) == 1
