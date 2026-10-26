**b** makes `FileStorage.save` go back to the start of the stream first. Before, a file whose content was read for a check, or that was saved once, was saved empty.

**a** adds `FileStorage.save_rows`, which reads the first line and then calls `save` to write the rest. It relies on `save` going on at the current position.

**Together** the header row, which `save_rows` promises to leave out, is written to the file again. There is no error.

**In practice:** the empty saved upload is a well-known surprise, and "save from here on" was never documented, only used.
