**a** skips leading `NAME=value` words when `tags_from_path` picks the interpreter. `parse_shebang` still returns the full command.

**b** adds `shebang_variables_from_file`, which reads those words from the result of `parse_shebang_from_file`.

**Compatible because** the skipping moved from the shared parser into the one caller that wants it, so b's function still sees the variables.
