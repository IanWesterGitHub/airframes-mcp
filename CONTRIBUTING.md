# Contributing to airframes-mcp

Thanks for your interest. airframes-mcp is a small, unofficial, community project that lets AI assistants look up Airframes.io data. Help of any size is welcome, from a typo fix to a new tool.

## Ways to help

- **Report a bug.** [Open an issue](https://github.com/IanWesterGitHub/airframes-mcp/issues/new) and say what you asked your AI assistant, what you expected, and what happened. If you can, include the tool name and the answer it gave. Leave out your API key, your `MCP_AUTH_TOKEN` and any demo link.
- **Suggest an idea.** Check the [roadmap issues](https://github.com/IanWesterGitHub/airframes-mcp/issues?q=is%3Aissue+is%3Aopen+label%3Aroadmap) first. If it's already there, a 👍 helps decide what comes next; if not, open a new issue.
- **Send a pull request.** For anything bigger than a small fix, please open an issue first so we can agree the approach before you spend time on it.

## Ground rules

These keep the project safe to run and fair to Airframes.io:

- **Read-only.** Tools only look things up. Nothing should write to Airframes or act on anyone's behalf.
- **Privacy first.** Station tools show only the position Airframes itself publishes. Never return IP addresses, raw GeoIP or user location fields, or owner details.
- **Go easy on the API.** It's a volunteer-run, pre-release service. Avoid designs that fetch lots of pages for one answer; existing tools cap paging for this reason.
- **No secrets in the repo.** Tests use made-up keys and tokens.

## Making a change

You'll need Python 3.11 or later. To try your change and run the tests:

```bash
git clone https://github.com/IanWesterGitHub/airframes-mcp && cd airframes-mcp
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest
```

The tests use mocked Airframes responses, so you don't need an API key or a network connection. Please add or update tests for anything you change.

To try the server with your AI assistant while you work, run `MCP_TRANSPORT=http airframes-mcp` and connect to `http://localhost:8000/mcp` as described in [the client guide](docs/clients.md). Message decoding also needs Node.js 18+ and `npm ci --prefix decoder`; everything else works without it.

If you change how the server calls the Airframes API, it's worth running the live checks against the real API too (they use `AIRFRAMES_API_KEY` if set):

```bash
AIRFRAMES_LIVE=1 pytest -m live tests/live -v
```

## Writing tools

AI assistants choose tools from their descriptions, so the description matters as much as the code:

- Start with a plain-English verb that says what the tool does ("Look up…", "Show…", "Find…").
- Say what it returns, and give an example of the input (for example `G-VNEW`).
- When something can't be done (no API key, nothing found), return a clear explanation rather than an error.

## What happens next

When you open a pull request, GitHub Actions runs the tests automatically. Once it's reviewed and merged, a new Docker image is built and published, and people pick it up the next time they update.

By contributing, you agree that your work is released under the project's [MIT licence](LICENSE).
