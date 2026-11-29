# Contributing to ToolStrike

Thanks for taking a look. Issues and pull requests are welcome.

## Set up

```bash
git clone https://github.com/anurag-gr/toolstrike.git && cd toolstrike
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"     # add ,eval for the AgentDojo harness
```

## Before you open a pull request

```bash
ruff check src tests
pytest
make check-results     # README numbers must match results/*.json
```

All of these run in CI. A pull request is ready when they pass.

## Ground rules for this project

- **No hand-typed numbers.** Every number in the README comes from a file in `results/` and is
  rendered by the results script. If you change a result, change the data or the analysis, not the text.
- Attack payloads run only against local test environments (AgentDojo, the bundled fixtures). Never against third-party services.
- The static scorer and the H1 decision rule are pre-registered. Changes go through a dated amendment in PREREGISTRATION.md before any new outcome is looked at.
- Ollama stays on 127.0.0.1. Nothing here binds to 0.0.0.0.
- Keep pull requests small and focused, with a clear description of what changed and why.

## Reporting bugs

Open an issue with the template that fits. For anything security-sensitive, follow [SECURITY.md](SECURITY.md).

By contributing you agree that your contributions are licensed under the project's
[MIT license](LICENSE).
