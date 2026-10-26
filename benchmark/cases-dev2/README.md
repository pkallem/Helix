# Second development set

34 pairs of parallel changes, 16 conflicts and 18 controls, for improving the conflict detector. Every
pair merges cleanly as text and each change works alone. In a conflict the combination breaks; in a
control it does not. The author did not read the detector, its results or the blind set.

**This is development data.** Do not report results on it as an evaluation.

| Category | Conflicts | Controls |
|---|---|---|
| api_change | 2 | 3 |
| concurrent_features | 3 | 4 |
| configuration | 3 | 3 |
| contradictory_rules | 2 | 2 |
| db_schema | 2 | 2 |
| refactor_feature | 2 | 2 |
| shared_utility | 2 | 2 |

- **Near twins.** Each conflict has a control with the same change B and a change A in the same place that
  is compatible. The pairs are not independent: keep twins together when splitting the data or computing
  intervals. `job-retries` and `seed-sowing-plan` have no twin.
- **Little static trace.** Six conflicts are coupled through file numbers, data files, registries, setting
  names, references in a text file or callbacks (`little_static_trace` in the manifest, the author's judgement).
- **Repositories.** The nine projects in `repos/` are synthetic: written for this set, small, and with fewer
  indirections than real code. All are Python. There are no third-party projects.

`cases/<id>/` has the format of `benchmark/cases`. `MANIFEST.json` gives the mechanism, twin and hash of each case.

    PYTHONPATH=src python benchmark/cases-dev2/validate_dev2.py [ids] [--repeat N]

runs the project's validator on this directory, two cases at a time.
