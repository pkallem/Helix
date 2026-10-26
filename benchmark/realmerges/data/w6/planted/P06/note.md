**b** makes `Group.list_commands` leave out hidden commands. Its docstring speaks of the commands that "should appear", and everything that lists commands skipped the hidden ones itself.

**a** adds `Group.walk_commands`, which goes through all nested commands and promises to include the hidden ones. It gets the names from `list_commands`.

**Together** hidden commands, and all commands below a hidden group, are missing from the walk. There is no error.

**In practice:** `list_commands` is the documented way to get the names, also for groups that load commands lazily, so a new helper uses it and not the `commands` attribute.
