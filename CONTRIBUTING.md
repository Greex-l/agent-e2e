# Contributing

Use synthetic tests and local services for examples. Read `AGENTS.md` and the
three skills under `.agents/skills/` before changing the runner.

Run the following checks before opening a pull request.

```sh
ruff check .
ruff format --check .
python -m pytest -q
agent-e2e bench
python tools/release.py
```

Do not include credentials, private test data, browser state, screenshots from
authorized systems or generated run artifacts. Keep repairs bounded and retain
negative controls for product regressions.
