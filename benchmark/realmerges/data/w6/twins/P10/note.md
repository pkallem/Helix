**a** converts the byte offsets of Python to character offsets before the error range is underlined.

**b** adds `Frame.expression`, which reads `Frame.last_instruction` as byte offsets.

**Compatible because** a converts only where the range is rendered. The stored `last_instruction` keeps the byte offsets, so b reads it in the unit it expects.
