# Title and abstract: which framing the results allow

**Outcome (2026-12-27): W4's mark is met and W5's claim is not reached. Framing B applies, with one more sentence. Framing A is ruled out** and kept below only for the record. The user's title stays in `main.tex` until the user decides.

**The user's original title (option 0).** *Helix: Semantic Optimistic Concurrency Control for Collaborative Multi-Agent Software Engineering.* It names the system and is accurate as a description. Its weakness: it promises a method, while the evidence is about when the method does not help.
A subtitle would repair that: *... : When Is a Merge Queue Enough?*

The question of the paper: **when does coordination above Git help, and when is a merge queue that tests the merge enough?**

## Which outcome is which

| W4 (blind) | W5 (real merges) | Use |
|---|---|---|
| mark met | at least 3 real defects from 2 projects, confirmed by a person | A |
| mark missed | claim not reached | B |
| **met** | **not reached** | **B, plus one sentence: the check works on unseen constructed cases, and need for it in practice is not shown (this is what happened)** |
| missed | reached | B, plus one sentence: recall on unseen cases is [x], yet the check found [n] confirmed defects. Do not use A |

"Not reached" in W5 does not mean that such conflicts are absent. It measures precision only.

## A. W4 met and W5 reached (ruled out by the result of W5; do not use)

**Title.** *When Passing Tests Are Not Enough: Merge Queues, Coordination and Generated Witnesses for Concurrent Coding Agents*

**Abstract.** Coding agents that work in parallel can produce changes that merge cleanly, pass their own tests and fail together. We ask when coordination above Git helps, and when a merge queue that tests the merge is enough. We built Helix, which combines versioned symbol reads, static conflict
detection, early notices and commits that publish exactly the tree that was tested. On development cases it showed no advantage over such a queue: 10 against 6 failed pairs of 48, a comparison whose criterion was fixed beforehand and failed. Suspicion-guided batching and a static filter for generated tests
failed their criteria too. In 380 real Python merges, tests revealed interference in 12, of which 11 came from one project. What remained was the case that a queue cannot see, where no test shows the conflict. There, one prompt over all open changes that writes tests, and a sandbox that runs them on each side
and on the merge, found [W4: x of y] conflicting pairs in unseen repositories with [z] false alarms. In 100 real merges without a visible conflict, readers judged [W5: n] of its [m] accepted tests to show real defects, from [p] projects. For the settings we studied, we recommend a merge queue first, and generated
witnesses where tests are thin. The conflict cases are small and constructed, and test generation for merge conflicts is prior work; the evidence is what is new.

*May be claimed:* the check adds something to a queue on these data. *May not be claimed:* a rate of hidden conflicts, an advantage for the coordination layer, or a new technique.

## B. W4 missed or W5 not reached (applies)

**Title.** *When Is a Merge Queue Enough? An Empirical Study of Coordinating Concurrent Coding Agents*

**Abstract.** Many recent systems coordinate coding agents above Git, with versioned intents, conflict prediction, notices or scheduling. In the work we read, the simplest alternative, a merge queue that tests the merged result, is rarely the baseline. We built one such system, Helix, and compared it with that queue, with criteria
written before each result. On development cases it showed no advantage: 10 against 6 failed pairs of 48 at 0.93 times the cost. Suspicion-guided batching saved 8.7% of test time where 25% was required, asking both authors about the merge failed, and a static filter for generated tests cost more than one prompt over
all changes. Two observations suggest why. When both authors' tests are present, they already fail on nearly all conflicts we constructed (21 of 22). And in 380 real Python merges, tests revealed interference in 12, 11 of them from one project. Replaying the recorded merge commits instead of recomputing the merges would have hidden those 11,
because developers had repaired them there. On unseen constructed cases our static detector was no better than chance (AUROC 0.45, 0.23 to 0.70). There, a model that writes tests found 14 of 15 conflicting pairs when the authors' tests were missing, and the same model found 15 when it was only asked, so running its tests showed no benefit. In 100 real merges the tests confirmed nothing, and asking named one merge that does fail.
The check thus works on unseen constructed cases, and need for it in practice is not shown. We report every hypothesis we tried, with its criterion and outcome. The cases are small and we used one small model, so the
result does not cover large repositories, slow suites or long tasks.

*Sources:* `benchmark/results/evaluation.txt`, `benchmark/results/w4-score.json`, `research/realmerges.md` (3.3, 3.4). *May be claimed:* no advantage was detected in this setting, the W4 mark was met on constructed cases, and how the studies were done. *May not be claimed:* that running generated tests helps, a rate of hidden conflicts, that a queue is as good as coordination (the study cannot show equality), or anything about large repositories.

## What the paper can offer in either case

1. **The comparison with the obvious baseline**, with negative results and criteria written first. On its own this is thin: 16 development cases.
2. **Real merges in Python**, recomputed and not taken as recorded, with both parents required to pass. The size and the clustering limit it. The point about recorded merges is the most reusable part.
3. **Commit integrity**: the published tree is the tested tree, also after a crash and in a checkout that a person is using. Merge queues have the first property. The second is engineering with fault-injection tests, not a scientific result.
4. **The witness check on unseen constructed cases**, with the result that running its tests showed no benefit over asking.
5. **A count of clean merges that were recorded differently from Git's result** (W8). Looking there is not a new idea; the count is data. Running the tests confirmed two conflicts outside Pygments, too few for the planned comparison, and this is no rate.

This is not yet a strong full paper at an IEEE venue. A workshop, a negative-results track or an experience paper fits better. Missing most: a set of natural conflicts, confirmed by people outside the project. Our own search for one ended short of its mark. After that: larger repositories with slow suites, a second model from another family, and a live comparison on unseen cases.
