# Contributing to airframes-mcp

Ideas, bug reports and pull requests are welcome. For anything bigger than a small fix, please [open an issue](https://github.com/IanWesterGitHub/airframes-mcp/issues/new) first so we can agree the approach.

## Running the tests

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
```

The tests mock the Airframes API, so you don't need a key to run them. The live checks against the real API are separate: `AIRFRAMES_LIVE=1 pytest -m live tests/live -v` (uses `AIRFRAMES_API_KEY` if set).

Message decoding needs Node.js 18+ and the bundled decoder: `npm ci --prefix decoder`.

## How the code is organised

Tools are grouped by topic in `src/airframes_mcp/tools/` (`airframes.py`, `messages.py`, `flights.py`, `live.py`, `stations.py`, `alerts.py`, `decode.py`). Each file has a `register(mcp, api)` function. To add a group, create a new file and list it in `tools/__init__.py`.

Each tool's docstring is what AI apps see as its description, so start it with a plain-English verb ("Look up…", "Show…") and say what it returns.

## What happens when you push

GitHub Actions runs the tests on Python 3.11 and 3.13, then builds the multi-arch Docker image (amd64 and arm64) and publishes it to GHCR. A separate daily job checks the real Airframes API for changes (see [Live API checks](README.md#live-api-checks)).
