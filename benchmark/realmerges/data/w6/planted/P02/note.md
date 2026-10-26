**a** makes `parse_shebang` skip leading `NAME=value` words after `env -S`, so that a script with `#!/usr/bin/env -S LC_ALL=C python3` is tagged as python.

**b** adds `shebang_variables_from_file`, which reads exactly those leading words from the tuple that `parse_shebang_from_file` returns.

**Together** the words are gone before b's function sees them: it returns `{}` for every file, without an error.

**In practice:** a parser that drops what its only caller does not need is a common fix; a second caller that needs the dropped part is written at the same time.
