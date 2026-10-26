# kiln

A small build tool. A recipe is an object with a method `do_<task>` per task; `@needs("other")` names the
tasks that go first. Settings come from the `[kiln]` section of an ini file.
