# Development

Python 3.11+ is required. Create a fresh virtual environment in the repository. Run the following from the repository root.

```sh
python -m pip install -e '.[session,dev]'
python -m ruff format --check .
python -m ruff check .
python -m mypy
python -m pytest --cov=hayashi_lib --cov-fail-under=90
python examples/offline.py
python -m build
python -m twine check dist/*
```

Tests use an in-process HTTP server, trusted update fixtures and simulated Telethon network calls. They never require a Telegram account. For opt-in integration checks use [the manual test plan](docs/ARCHITECTURE.md).

Keep type annotations, document changed contracts, include a regression test and update the changelog. Contributions must be compatible with AGPL-3.0-only. Do not include production chat exports, personal data or credentials in fixtures. Do not upload distributions without approval.
