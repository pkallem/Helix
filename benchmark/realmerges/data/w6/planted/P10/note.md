**a** changes the unit of the columns in `Frame.last_instruction`. Python reports UTF-8 byte offsets, but `Syntax.stylize_range` needs character offsets, so the wrong part of a line with non-ASCII text was underlined. The columns are now converted when the trace is extracted.

**b** adds `Frame.expression`, the source text of the failing expression. It reads `last_instruction` as byte offsets, which it was, and slices the encoded line.

**Together** character offsets are applied to bytes: `expression` is a shifted piece of text as soon as the line has a non-ASCII character. For ASCII lines nothing is wrong.

**In practice:** the field has the type `int` in both units and did not document which one it holds.
