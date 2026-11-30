# solar-orchestrator

## Development

Install the locked development environment with [uv](https://docs.astral.sh/uv/):

```bash
uv sync --frozen
```

Run the checks through the managed environment:

```bash
uv run python -m unittest discover -s tests -p "test_*.py"
uv run ruff check .
```

Update the dependencies and lockfile together with `uv lock --upgrade`.