# Conflict detection

How `src/helix/conflict/` decides whether two concurrent changes fit together. It reads code and runs nothing;
running the merged code is the verifier's job. Its output is evidence for choosing what to run, not a verdict.

## Comparison

Each side has a base and a head snapshot of the program graph (symbols, dependency edges with provenance and
confidence). For an ordered pair (writer W, reader R):

- **Write set of W:** symbols whose fingerprint differs between W's base and head.
- **Read set of R:** dependency edges that leave code R changed, or that its base did not have. Unchanged code that
  calls W's symbols belongs to the trunk and is checked there.
- **Three-way:** R's version of a symbol is compared with R's version *after W's edit is applied to it*, so
  something R added is never mistaken for something W removed.

Both directions are checked, then the symmetric signals. Findings are grouped by (W, R, changed symbol), and each
conflict lists its (changed symbol, reader symbol) pairs.

## Signals

| Signal | Weight | Compares |
|---|---|---|
| `removed_symbol_used`, `call_incompatible` | 0.95 | a removed or renamed symbol with its uses; the arguments of each call with the new signature |
| `removed_field_used`, `async_changed` | 0.85 | removed members and SQL columns with those the reader names; awaited or not |
| `assumption_violated` / `assumption_at_risk` | 0.80 / 0.40 | declared assumptions with the new value, signature, fields or body |
| `write_write` | 0.75 | the statements each side changed in one function (below) |
| `duplicate_key` | 0.75 | file numbers and registered names that both sides add |
| `argument_meaning_changed` | 0.75 | which parameter each argument of an unchanged call now reaches |
| `architecture`, `import_cycle` | 0.60, 0.45 | new imports with the rules file, and with the other side's new imports |
| `return_changed` | 0.55 | old and new return type with what the caller does with the result |
| `default_changed`, `value_changed`, `schema_or_config_changed` | 0.50 | defaults a call relies on; constants; tables, keys and packages |
| `interface_changed` | 0.45 | new or lost exceptions, field types, immutability, other signature changes |
| `intended_overlap` | 0.45 | declared intentions, before there is code |
| `read_version_mismatch`, `runtime_dependency` | 0.30 | what a caller can notice of a changed body (below); the second for calls seen only in a trace |
| `shared_test`, `shared_caller`, `transitive_dependency` | 0.30, 0.20, 0.20 | common dependents; uses through unchanged code, up to 3 steps |
| `co_change` | 0.12 | files that usually change together; supports other findings, never stands alone |

`file_overlap` (0.50) is used only when the graph is switched off for an ablation.

**What a caller can notice** (Python). Changed statements are found by comparing syntax trees. Parameters the caller
cannot know take their defaults first. Log lines, annotations, extra selected columns and arguments for new fields are
ignored. What remains may change the result, the exceptions, whether `None` can come back, or outside effects. It counts
only if the caller uses that part: an ignored result does not count.

**Uses that now reach other code.** A new override, a removed override and a module-level definition that hides an imported
name send existing uses to another definition. The two definitions are compared as if one had been edited into the other,
with the same signals: normally `read_version_mismatch`, or the interface signals if the signatures differ. An
equivalent body, or one that only passes its arguments on to the other, is no finding. These are never DETECTED: which
class an object has is only known at run time.

**Whether two edits interact** (Python). The strongest of: the same statement, or a name one side removed and the other uses
(1.0); a variable one sets and the other uses or sets (0.9); the same through unchanged code (0.6); an early exit before
the other's code (0.2-0.4); effects on one object, or two inputs of the returned value (0.3); none of these (0.1).

## Risk

Each finding has a value in [0, 1]: how strongly the reader is affected, times the edge confidence where an edge links the
two. The highest value per signal counts, and signals combine by noisy-or:

    risk = 1 - product over signals of (1 - weight * value)

One dependency is counted once: a file's import is dropped when the function using the name is examined.
Conflicts below 0.15 are not recorded unless certain. Risk is a ranking score, **not a probability**.

## DETECTED and SUSPECTED

**DETECTED** means the combination is wrong by static reading:

- code reaches a symbol that is gone, or a literal call no longer binds, over a verified edge of confidence at least
  0.95, where the merge cannot have repaired the use;
- a declared assumption held with confidence of at least 0.9 is contradicted;
- one side deletes what the other edits.

**A removed or renamed symbol** is certain only if the name in the reader's code leads nowhere in the combined code. Python
names are followed through imports, star imports, aliases and packages, with each file as the side that changed it left
it; TypeScript and JavaScript names through the import and export links of the graph. If the name still leads to the same
symbol, only its content is compared. If it leads to something else, the two are compared as one edit. A member needs the
module path only where the code names its class. The finding is SUSPECTED, and says why, if objects can have the member
another way (a base class outside the project, a decorator, a metaclass, `__getattr__`, an attribute of that name), if a
module on the way has invisible names, or if the code is prepared for the error (`except`, `pytest.raises`).

It depends on the graph being right, so it is not a proof. Everything else is **SUSPECTED**, a reason to run a check.

## Blind spots

- **Coupling without an edge:** the same dictionary key on untyped objects, names in data or text files, callbacks, the unit or
  meaning of a value. Only duplicate keys, SQL columns and uniquely named members are matched without an edge.
- **Meaning:** two edits that are each consistent but contradict each other as rules.
- **Languages:** the two statement-level analyses are Python only. Elsewhere any body change counts as noticeable, and two edits
  of one function score a fixed 0.8 (1.0 if both changed its interface differently).
- **Inside a function** the analysis ignores statement order in data flow and does not follow called methods or aliases.
  "No interaction found" lowers a score; it proves nothing.
- **SQL** is read lexically from string literals: no query builders, and unqualified names in joins count half.
- **Redirected uses** are followed for direct uses only. The receiver's class is judged by the related classes the calling
  function names; if it names none, any class is assumed possible. A call through a base type that already had overrides
  has a low edge confidence and often stays below the recording threshold. Module names are resolved for Python only. A new name
  that hides a builtin, and an import that replaces another import, are not examined.
- **Unreadable files.** When an edit leaves a file with a syntax error or binary content, its symbols count as neither
  removed nor unchanged. Direct uses of them are SUSPECTED (`read_version_mismatch`), never DETECTED.
- **Code the analysis cannot cope with** counts as unknown, not as unchanged. It is logged and listed in
  `ConflictDetector.notes`.
- **Early prediction** from declared writes alone is weak: on the development cases it reported 2 of 22 conflicts and 4 of 22
  compatible pairs.

## Constants set by hand

None of these is fitted or calibrated.

| Constant | Value |
|---|---|
| Signal weights | table above |
| Result changed: another kind of value or callers had to be adapted / unclear / same kind | 1.0 / 0.8 / 0.6 |
| Only outside effects changed / result mapping has more keys | 0.6 / 0.5 |
| New exception: caller tests for the lost `None` / not handled / handled by every call | 1.0 / 0.8 / 0 |
| Only the return annotation changed | factor 0.3 |
| Member matched by name only | factor 0.8 |
| Each further transitive step | factor 0.7 |
| Declared intention: body / unspecified / value / other change | 0.5 / 0.6 / 0.8 / 0.9 |
| Minimum risk / certain edge | 0.15 / 0.95 |

`compat.return_effect` holds a further small table (0.2 to 1.0) of return type changes against uses.

**How they were chosen, for disclosure.** Most weights were set before any benchmark case was seen. The statement-level
rules and their values, and `duplicate_key`, were designed with the 44 development cases (`dev`, `dev2`) in view, so results on those cases
are not an evaluation, and leaving one repository out does not remove that bias. A refit of the weights was tried by a rule
written beforehand: shrink each weight towards the share of its evidence that came from conflicts, and adopt the result if AUROC and
twin score, leaving one repository out, are no worse. It qualified (AUROC 0.875 against 0.861, same twin score) but was **not
adopted**, because false alarms rose from 8 to 13 of 22. That is a departure from the rule, made after seeing the result.
