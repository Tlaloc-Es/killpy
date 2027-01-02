# AGENTS.md

## Project Overview

`killpy` is a Python CLI/TUI utility to find and remove Python-related environments and free disk space.

Main capabilities:

- Discover local virtual environments (`.venv` and folders containing `pyvenv.cfg`)
- Discover environments managed by Conda, Poetry, Pipenv, Hatch, pyenv and tox
- Discover `pipx` packages, `uv` tools and uv-managed Python installs
- Discover build artifacts (`dist/`, `build/`, `*.egg-info`, `*.dist-info`) and
  cache directories (`__pycache__`, `.mypy_cache`, `.pytest_cache`, `.ruff_cache`,
  plus the global pip/uv caches when they sit inside the scan path)
- Delete what the user selects: Conda environments, `pipx` packages and `uv` tools
  go through their own CLI (`conda env remove`, `pipx uninstall`,
  `uv tool uninstall`); everything else is removed from the filesystem

Primary UX:

- Interactive terminal UI (Textual app) for listing and deleting environments
- Headless subcommands for scripts and CI: `list`, `info`, `delete`, `stats`,
  `doctor`, `find` and `clean` (see "CLI Surface" below)

## Goal

Help users reclaim disk space safely by surfacing Python environments with size info and allowing explicit deletion actions.

## Tech Stack

- Python `>=3.11` (CI and classifiers cover 3.11–3.14; ruff targets `py311`)
- `click` for CLI command routing
- `textual` for interactive terminal UI
- `rich` as a dependency used by Textual ecosystem and terminal rendering

Reference links:

- Textual docs: https://textual.textualize.io/
- Textual repository: https://github.com/Textualize/textual
- Rich docs: https://rich.readthedocs.io/en/latest/introduction.html
- Rich repository: https://github.com/Textualize/rich

Packaging and tooling:

- `pyproject.toml` (PEP 621 metadata)
- `uv` support (`[tool.uv] package = true`)
- Commit/version workflow via `commitizen`
- Lint/type/test dev tooling declared under `[dependency-groups].dev`

## Repository Structure

Top-level:

- `pyproject.toml` — package metadata, dependencies, scripts, tool config
- `README.md` — user documentation
- `CHANGELOG.md` — release history
- `.github/workflows/` — CI/release automation

Package layout (`killpy/`):

- `__main__.py` — CLI entrypoint (`killpy` script); the `cli` click group,
  the `--delete-all` fast path, and subcommand registration
- `cli.py` — Textual app (`TableApp`) and interactive actions
- `models.py` — shared dataclasses: `Environment` (core contract),
  `PackageInfo`, `EnvironmentInfo`, plus `GitInfo`, `ScoredEnvironment`,
  `Suggestion`, `ScanRecord`
- `env_info.py` — shared environment inspection helpers (Python version
  detection and `*.dist-info/METADATA` package readers shared by `info` and `find`)
- `scanner.py` — `Scanner`: orchestrates detectors, deduplicates results
- `cleaner.py` — `Cleaner`: deletion via `shutil.rmtree`, `conda env remove`,
  `pipx uninstall`, or `uv tool uninstall` (routed by `Environment.managed_by`)
- `subprocess_utils.py` — `run_with_timeout`: bounded runner for the read-only
  tool probes (conda, pipx, uv, git) that kills the tool's whole process tree
- `commands/clean.py` — `killpy clean` subcommand
- `commands/delete.py` — `killpy delete` subcommand
- `commands/list.py` — `killpy list` subcommand
- `commands/stats.py` — `killpy stats` subcommand
- `commands/doctor.py` — `killpy doctor` subcommand (health report + scoring)
- `commands/find.py` — `killpy find` subcommand (locate a package across envs)
- `commands/info.py` — `killpy info` subcommand (inspect one env's Python version and packages)
- `commands/_utils.py` — shared command helpers (`filter_envs`, `partition_in_use`)
- `intelligence/` — scoring layer: `git_analyzer.py`, `scoring.py`,
  `suggestions.py`, `tracker.py` (scan-history persistence)
- `cleaners/__init__.py` — `remove_pycache` helper
- `files/__init__.py` — file-size helpers (`get_total_size`, `format_size`)
- `detectors/` — one detector class per environment type:
  - `base.py` — `AbstractDetector` interface
  - `venv.py` — `.venv` dirs and `pyvenv.cfg`-based envs
  - `pyenv.py` — pyenv-managed Python versions
  - `poetry.py` — Poetry global virtualenv cache
  - `conda.py` — Conda environments
  - `pipx.py` — pipx packages
  - `hatch.py` — Hatch environments
  - `pipenv.py` — Pipenv virtualenvs
  - `tox.py` — tox `.tox` directories
  - `uv.py` — uv tool environments (`uv tool install`) and uv-managed Python installs
  - `artifacts.py` — build artifacts (`dist/`, `build/`, `*.egg-info`, `*.dist-info`)
  - `cache.py` — cache dirs (`__pycache__`, `.mypy_cache`, `.pytest_cache`, …)

## Runtime Flow (Important for Agents)

1. User runs `killpy`.
1. `killpy.__main__.cli` launches `TableApp`.
1. `TableApp` renders UI immediately, then starts background scanning.
1. Results are appended progressively to tables while scanning continues.
1. User can mark/delete envs or uninstall pipx packages.

Recent behavior to preserve:

- Non-blocking startup with visible loading state
- No forced tab/focus jumps during background loading
- Compact path display in venv table with full selected path shown separately
- `--path` option for `killpy` root scan path (defaults to current directory)

## CLI Surface

Root command (launches the TUI, or scans-and-deletes with `--delete-all`):

- `killpy [--path DIR] [--exclude/-E PATTERNS] [--delete-all/-D] [--yes/-y] [--force] [--version]`

Subcommands (registered in `__main__.py`):

- `killpy clean [--path DIR]` — remove `__pycache__` directories
- `killpy list [--path DIR] [--type TYPE]... [--older-than DAYS] [--min-size SIZE] [--sort/-s size|date|name] [--reverse/-r] [--json|--json-stream] [--quiet/-q]`
- `killpy delete [--path DIR] [--type TYPE]... [--older-than DAYS] [--min-size SIZE] [--dry-run] [--yes/-y] [--force]`
- `killpy stats [--path DIR] [--min-size SIZE] [--json] [--history]`
- `killpy doctor [--path DIR] [--min-size SIZE] [--json] [--all]`
- `killpy find PACKAGE [--path DIR] [--type TYPE]... [--min-size SIZE] [--json]`
- `killpy info ENV [--json]`

Every command accepts `-h`/`--help`. See `docs/user-guide/cli.md` for the
authoritative, detailed reference.

## Key Data Shapes

The shared contract is the `Environment` dataclass (`models.py`):

- `path: Path`, `name: str`, `type: str`, `last_modified: datetime`,
  `size_bytes: int`, `managed_by: str | None`, `is_system_critical: bool`
- `size_human` and `last_modified_str` are computed `@property` values;
  `to_dict()` produces the JSON contract used by `list`/`find`/`doctor --json`.

The TUI (`cli.py`) stores rows as `VenvRow` / `PipxRow` `TypedDict`s at render
time (keys such as `path`, `type`, `size`, `size_human`, `health`, `status`,
`environment`), built from `Environment` objects — these are a UI-layer detail,
not the cross-layer contract.

## Conventions and Guardrails

- **Read the internal reference docs first:** `dev-docs/CODING_CONVENTIONS.md`
  (the rules this codebase follows), `dev-docs/ARCHITECTURE_ANALYSIS.md`
  (layering + trade-offs), and `dev-docs/ADDING_A_DETECTOR.md` (detector guide).
- Keep changes minimal and focused; avoid broad refactors.
- Preserve keyboard bindings and existing interaction model unless explicitly requested.
- Prefer instance-level mutable state in `TableApp` (avoid mutable class attributes).
- Avoid global logging side-effects at import time.
- Handle missing tools (`conda`, `pipx`, Poetry dirs) gracefully.
- For long-running scans, prioritize perceived responsiveness.

## Development Notes

- If running locally without dependencies, UI imports may fail until package deps are installed.

- Syntax validation shortcut:

  - `uv run python -m compileall killpy`

- Typical local install/dev workflows:

  - `pip install -e .`
  - or use `uv`-based workflows for dependency management/build.

## Suggested Agent Tasks

Good first tasks for coding agents:

- Improve robustness of parsers for external command output (`conda`, `pipx`)
- Add or improve tests around the `Environment.to_dict()` JSON contract and path handling
- Keep README examples aligned with CLI options
- Improve UX messages while preserving compact layout
