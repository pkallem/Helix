**a** adds the existing comment as a third element to the `remove_table_comment` diff tuple.

**b** adds `describe_diffs`, which writes one line for each diff tuple.

**Compatible because** the last branch of b takes the directive and the item and ignores any further elements, so it accepts the short and the long form of the tuple.
