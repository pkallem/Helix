# Brief for everyone building Helix

Helix is a local-first semantic coordination layer above Git for parallel coding agents.
Research idea: semantic optimistic concurrency control. Each agent's change is a versioned
transaction with read set, write set, assumptions and contracts. Conflicts are predicted before
integration and confirmed by running the combined patch. Headline demo: two agents' changes merge
cleanly in Git, pass alone, fail together; Helix detects it, tells the right agent, gets a
revision and verifies the combination.

Read first: `docs/CONTRACTS.md`, `src/helix/core/models.py`, `core/store.py`, `core/gitio.py`.

Rules
- Several agents work in this directory at once. Edit only the paths you own. If you need a change in
  someone else's area, or in `core/` or CONTRACTS.md, put it in your final report; do not make it.
  If another module you call has not landed yet, code to the contract and test with small fakes or
  hand-built Snapshots, then retest against the real module before you finish if it exists by then.
- Python: `.venv/bin/python` (3.12). Add no Python dependency without saying so. Work only inside this
  directory and your scratch directory. Do not run `git init`, commit or push here. Test repositories
  belong in temp directories. Never touch sibling projects.
- Honest engineering: no stubs, no fabricated numbers, no claims of proof. If something is out of
  reach, leave it out and report it. Docker does not respond on this machine; do not wait on it.
- Test real behaviour, including failure cases. Keep code compact and readable; comments explain why.
- Speed: the machine has 8 cores shared by 8 agents. Keep your own test run under about a minute, run
  at most two CPU-heavy processes at once, and use timeouts. Stop only processes you started.
- No API keys or paid calls unless your task says so. Never print or store a secret.
- Finish with a short report: what works and how you tested it, what does not, and contract changes needed.
