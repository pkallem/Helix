**b** changes the order of the hook implementations that `add_hookcall_monitoring` hands to its `before` and `after` functions. It was the internal order (called last to first) and is now the order of the calls.

**a** adds `PluginManager.record_hookcalls`, which is built on `add_hookcall_monitoring` and reverses the internal order to list the plugin that is called first at the front.

**Together** the list is reversed twice, and the plugin that is called last comes first.

**In practice:** the internal order is a well-known oddity of the project. One author hides it at the source while another one compensates for it in a new caller.
