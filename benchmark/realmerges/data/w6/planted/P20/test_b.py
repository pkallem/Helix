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


def test_monitoring_gets_implementations_in_call_order():
    pm = _manager()
    seen = []

    def before(hook_name, hook_impls, kwargs):
        seen.append([impl.plugin_name for impl in hook_impls])

    def after(outcome, hook_name, hook_impls, kwargs):
        seen.append([impl.plugin_name for impl in hook_impls])

    undo = pm.add_hookcall_monitoring(before, after)
    pm.hook.collect(arg=1)
    undo()
    assert seen == [["early", "two", "one"]] * 2
