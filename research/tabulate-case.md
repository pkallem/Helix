# Please judge: is this a real defect? (Tabulate, one page)

In 2022 two changes to the Python package Tabulate were merged. Each worked alone. Together they crash on one rare input. A model named the pair;
a program run confirmed the crash. Whether it counts as a **defect** is a judgement, and our rules leave that to a person.

## Try it

    pip install tabulate==0.9.0
    python -c 'from tabulate import tabulate; print(tabulate([[1]], headers=["True"], maxheadercolwidths=2))'

The states below were run from the repository's source files on 2026-12-27. The published package was not installed; that release 0.9.0 crashes
follows from the commit that set its version number.

| State | Header `"Name"` | Header `"True"` |
|---|---|---|
| Change A alone (`431b9de8`) | wrapped: `Na` / `me` | wrapped: `Tr` / `ue` |
| Change B alone (`e8e3091d`) | option does not exist yet | option does not exist yet |
| **Both merged (`34dec68b`, 2022-06-22)** | wrapped | **`AttributeError: 'bool' object has no attribute 'expandtabs'`** |
| Just before the repair | wrapped | `AttributeError: 'bool' object has no attribute 'splitlines'` |
| Repair (`886e2ed8`, 2026-03-04) | wrapped | wrapped: `Tr` / `ue` |

## Why it happens

A added the option to wrap long headers and used an existing helper for it. B changed that helper so that it turns text that looks like a value into that
value. So the header `"True"` becomes the boolean `True`, which cannot be wrapped.

## For and against

- **For:** valid input, an unhandled crash, right before the merge, and right again since the later change.
- **Against:** the input is rare, no user report is known to us, and the repairing commit speaks of missing values, not of this case.

## Your answer

- [ ] A real defect caused by combining the two changes
- [ ] Not a defect, because:
- [ ] Cannot tell

Whatever the answer, it is one case. It is no rate, and our mark of three confirmed defects from two projects stays missed. The code and its repair are
public, so the model may have known them.
