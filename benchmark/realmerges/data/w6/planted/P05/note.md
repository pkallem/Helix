**a** adds a third element, the existing comment, to the `remove_table_comment` diff tuple, as `add_table_comment` already has.

**b** adds `describe_diffs`, which turns the tuples of `compare_metadata` into one line each. Its last branch covers all directives with two elements, among them `remove_table_comment`, and unpacks exactly two.

**Together** `describe_diffs` raises `ValueError: too many values to unpack` as soon as a table comment was removed. All other diffs still work.

**In practice:** the diff tuples have no declared type, so adding a field looks harmless, and a consumer has to learn each form by reading the code of its day.
