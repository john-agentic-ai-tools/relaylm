# Contributing to RelayLM

Thank you for your interest in contributing to RelayLM! This guide will help you get started.

## Development Setup

1. **Clone the repository**:

   ```bash
   git clone https://github.com/john-agentic-ai-tools/relaylm.git
   cd relaylm
   ```

2. **Create a virtual environment**:

   ```bash
   python -m venv .venv
   source .venv/bin/activate
   ```

3. **Install in development mode**:

   ```bash
   pip install -e ".[dev]"
   ```

4. **Verify the setup**:

   ```bash
   relaylm --help
   ```

### Developing on Windows (WSL2)

Use a WSL2 Ubuntu (or compatible) distro. Clone the repo into the Linux
filesystem (`~/code/relaylm`) — not under `/mnt/c/...` — to avoid slow
cross-filesystem I/O. From there the `uv`, `pytest`, `ruff`, and `mypy`
commands below work exactly as on Linux. See
[Running on Windows (WSL2)](docs/guide.md#windows-wsl2) for prerequisite
setup.

If you use the same checkout from both WSL and Windows (for example a clone
under `/mnt/c/...`), give WSL its own virtualenv. Otherwise each side's
`uv run` tries to rebuild the other's `.venv`, and Windows fails with
`failed to remove file ...\.venv\lib64: Access is denied`. Add this to your
WSL `~/.bashrc`:

```bash
export UV_PROJECT_ENVIRONMENT=.venv-linux
```

WSL then uses `.venv-linux` and Windows keeps `.venv`. If you already hit
the error, remove the broken venv from WSL with `rm -rf .venv`, or from
Windows with `cmd /c rmdir .venv\lib64`.

## Running Tests

```bash
# Run the full test suite
pytest

# Run with coverage
pytest --cov=relaylm

# Run specific test file
pytest tests/unit/test_model_selector.py
```

## Linting and Type Checking

```bash
# Lint check
ruff check src/ tests/

# Auto-fix lint issues
ruff check --fix src/ tests/

# Format check
ruff format --check src/ tests/

# Auto-format
ruff format src/ tests/

# Type check
mypy src/
```

## Adding a Model to the Registry

The curated model catalog at `src/relaylm/models/registry.py` drives
auto-sizing — RelayLM uses each entry's architectural numbers to compute
the right vLLM memory flags for the user's hardware.

To add a new model:

1. **Find the upstream `config.json`** on the model's Hugging Face page
   (e.g.
   [Qwen3-1.7B/config.json](https://huggingface.co/Qwen/Qwen3-1.7B/blob/main/config.json)).
2. **Read these fields**:
   - `hidden_size` → `hidden_size`
   - `num_hidden_layers` → `num_layers`
   - Parameter count → `params_b` (usually in the model name; check the
     model card if uncertain).
   - Default dtype → `dtype` (`fp16` for most chat models; `bf16` for
     some Llama/Qwen variants).
3. **Append a `ModelSpec(...)`** to the `REGISTRY` tuple. Ordering
   doesn't matter for correctness, but keep entries grouped by family
   for readability.
4. **Add a smoke test** in `tests/unit/test_model_registry.py` (the
   `TestRegistryEntries` class already validates that every entry has
   realistic numbers — a new entry will be covered automatically).
5. **Run `pytest tests/unit/test_model_registry.py -v`** to confirm.

The heuristic fallback (`heuristic_spec`) handles unknown models for
users, but adding an entry to the registry gives accurate sizing — well
worth it for any model you expect users to run regularly.

## Coding Standards

- **PEP 8**: Follow Python's style guide
- **Type hints**: Required for all public APIs
- **TDD**: Test-First Development per the [project constitution](.specify/memory/constitution.md)
  - Tests MUST be written before implementation code
  - Tests MUST fail initially (Red phase)
  - Tests MUST pass after implementation (Green phase)
- **Dependencies**: Declare explicitly in `pyproject.toml` with version constraints

## Pull Request Process

1. Create a feature branch from `main`:

   ```bash
   git checkout -b my-feature-branch
   ```

2. Make your changes with granular, atomic commits

3. Run the full quality gate before submitting:

   ```bash
   ruff check src/ tests/
   mypy src/
   pytest
   ```

4. Push your branch and open a pull request

5. In your PR description, include:
   - What the change does
   - Why it's needed
   - Test evidence (output showing Red before implementation, Green after for TDD)

6. Your PR will be reviewed by maintainers. Address any feedback and update as needed.

Give your PR a title that describes the change for users: merged PR titles
become the release notes.

## Releasing

1. On a `release/vX.Y.Z` branch, set `version` in `pyproject.toml` and merge
   it into `main` through a PR.
2. Run the **Release** workflow on `main` (Actions → Release → Run workflow).
   It runs the gates, publishes to PyPI, then tags `vX.Y.Z` and creates the
   GitHub Release. Its notes list the PRs merged since the previous release.
3. Before running it, fix any vague titles among those PRs: the notes use them
   as they are.

## Questions?

Open an issue on GitHub or reach out to the maintainers.
