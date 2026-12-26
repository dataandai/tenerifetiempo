# Backend

A `backend` mappából, PowerShellből vagy Git Bashből. Docker nem kell hozzá.

```
uv sync --locked
uv run pytest
uv run ruff check .
uv run mypy
```

Az adatbázistesztek futó tesztszervert igényelnek: `uv run pytest -m db`. A menet a [runbookban](../docs/runbook.md) van.
