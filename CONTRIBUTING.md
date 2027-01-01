# Contributing to airframes-mcp

Thanks for your interest. airframes-mcp is a small, unofficial, community project that lets AI assistants look up Airframes.io data. Help of any size is welcome, from a typo fix to a new tool.

## Ways to help

- **Report a bug.** [Open an issue](https://github.com/IanWesterGitHub/airframes-mcp/issues/new) and say what you asked your AI assistant, what you expected, and what happened. If you can, include the tool name and the answer it gave. Leave out your API key, your `MCP_AUTH_TOKEN` and any demo link.
- **Suggest an idea.** Check the [roadmap issues](https://github.com/IanWesterGitHub/airframes-mcp/issues?q=is%3Aissue+is%3Aopen+label%3Aroadmap) first. If it's already there, a 👍 helps decide what comes next; if not, open a new issue.
- **Send a pull request.** PRs are fine for simple changes. However, for anything bigger than a small fix, please open an issue first so we can agree the approach before you spend time on it.

## Ground rules

These keep the project safe to run and fair to Airframes.io:

- **Read-only.** Tools only look things up. Nothing should write to Airframes or act on anyone's behalf.
- **Privacy first.** Station tools show only the position Airframes itself publishes. Never return IP addresses, raw GeoIP or user location fields, or owner details.
- **Go easy on the API.** It's a volunteer-run, pre-release service. Avoid designs that fetch lots of pages for one answer; existing tools cap paging for this reason.
- **No secrets in the repo.** Tests use made-up keys and tokens.
- **Clear tool descriptions.** AI assistants choose tools by reading their descriptions, so start each one with a plain-English verb ("Look up…", "Show…") and say what the tool returns.

By contributing, you agree that your work is released under the project's [MIT licence](LICENSE).

## Making a change

You'll need Python 3.11 or later. To try your change and run the tests:

```bash
git clone https://github.com/IanWesterGitHub/airframes-mcp && cd airframes-mcp
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
```

The tests use mocked Airframes responses, so you don't need an API key or a network connection. Please add or update tests for anything you change.

To try the server with your AI assistant while you work, run `AIRFRAMES_API_KEY=af_... MCP_TRANSPORT=http airframes-mcp` and connect to `http://localhost:8000/mcp` as described in [the client guide](docs/clients.md). Message decoding also needs Node.js 18+ and `npm ci --prefix decoder`; everything else works without it.

If you change how the server calls the Airframes API, it's worth running the live checks against the real API too (they need an [Airframes API key](README.md#get-an-airframes-api-key)):

```bash
AIRFRAMES_API_KEY=af_... AIRFRAMES_LIVE=1 pytest -m live tests/live -v
```

## Releasing (maintainer)

1. Set the new version in `pyproject.toml`, `src/airframes_mcp/__init__.py` and `server.json` (twice: `version` and the image tag in `identifier`). The tests fail if they don't match.
2. Merge to `main`.
3. On GitHub, open **Releases → Draft a new release**, create a tag such as `v0.16.1` on `main`, and publish it.

CI then builds the versioned image and lists that version in the [official MCP Registry](https://registry.modelcontextprotocol.io). A published registry version can't be edited, so check `server.json` first; to change anything, release a new version.
