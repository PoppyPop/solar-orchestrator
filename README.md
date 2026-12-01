# solar-orchestrator

## Development

Install the locked development environment with [uv](https://docs.astral.sh/uv/):

```bash
uv sync --frozen
```

Run the checks through the managed environment:

```bash
uv run python -m unittest discover -s tests -p "test_*.py"
uv run python -m coverage run --source=custom_components/solar_orchestrator -m unittest discover -s tests -p "test_*.py" && uv run python -m coverage report -m
uv run ruff check .
```

To test the integration in Home Assistant, use the VS Code tasks:

- **Home Assistant: prepare test configuration** creates the local test config and links `custom_components`.
- **Home Assistant: check test configuration** validates the configuration.
- **Home Assistant: launch for testing** starts Home Assistant with debug logging and opens the web UI.

The test configuration is stored in `config/`; runtime state is ignored by Git.

Update the dependencies and lockfile together with `uv lock --upgrade`.