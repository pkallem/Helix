**b** lets `Group.list_commands` leave out hidden commands, but only for a caller that passes `include_hidden=False`.

**a** adds `Group.walk_commands`, which includes hidden commands and gets the names from `list_commands(ctx)`.

**Compatible because** the default of the new argument keeps the old result, so the call in a still returns every name.
