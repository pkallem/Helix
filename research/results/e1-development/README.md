Older split-half runs of the links from recorded test runs (E1), development data, engine `36e0a342576be271` (before freeze 2), taken before
the script refused incomplete runs.

- mpmath: lacks `test_format.py`, which hit the time limit. Replaced by the complete run in `research/results/`.
- pint: no file here. An early run lost two files on a busy machine and showed 76%; it is invalid. The complete run in `research/results/` gives 38%.
- joblib, jsonschema, networkx, referencing: the only runs there are. No file of the measured half was lost; for the recorded half that was not stored, so completeness is not shown.
