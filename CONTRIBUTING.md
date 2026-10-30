# Contributing

## Set up

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,mcp,bench,witness]"
(cd ui && npm install && npm run build)
```

## Before you open a pull request

```bash
ruff check src tests scripts examples
pytest tests/interfaces tests/verify      # or the directories your change touches
(cd ui && npm test)                       # if you changed the dashboard
```

No test needs a key or the network. Tests that need a sandbox are skipped where there is none.

## House rules

- **Say only what was run.** The tool never calls two changes "compatible" or "safe"; it says what it checked. Messages and docs follow the same rule.
- **Text from a repository is untrusted.** Clean it before printing (`cli/output.py`), and never let it act as an instruction to a model.
- **Nothing leaves the machine by default.** A feature that sends code somewhere needs its own flag.
- **A bug fix comes with a test that failed before it.**

## Pictures in the README

```bash
python scripts/diagrams.py                 # diagrams, light and dark
python scripts/record_terminal.py          # terminal recording; one model request, below $0.01
python scripts/record_terminal.py --render # draw it again without running anything
python scripts/record_dashboard.py         # dashboard; scripted agents, needs Chrome and Node
```

They need `pip install pillow pyte numpy`. The recordings show real runs. Please don't edit them by hand.
