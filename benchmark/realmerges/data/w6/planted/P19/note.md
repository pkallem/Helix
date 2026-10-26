**a** narrows the exception that `resolve_path` raises. `TargetModuleNotFoundError` now means that the target module does not exist. If the target exists but fails to import something else, the original `ModuleNotFoundError` is passed on.

**b** adds `missing_ok` to `wrap_function_wrapper`. It catches `TargetModuleNotFoundError`, and promises to skip a module that cannot be imported because it or one of its dependencies is not installed.

**Together** a target with a missing dependency raises `ModuleNotFoundError` in spite of `missing_ok=True`.

**In practice:** the caught class still exists and still is raised in the common case, so the narrower meaning shows only for a module with a missing dependency.
