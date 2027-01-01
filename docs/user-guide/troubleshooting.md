---
title: Troubleshooting — common killpy problems and fixes
description: What to check when conda or pipx results are missing, tool-managed deletions fail, or killpy clean removes less than you expected.
---

# Troubleshooting

## `conda` environments do not appear

The Conda detector only runs when `conda` is available on `PATH`.

Check:

```bash
conda env list
```

If that command does not work in your shell, `killpy` will skip Conda detection.

`killpy` also waits at most 60 seconds for it. If `conda env list` takes longer,
Conda environments are left out of the results. The interactive UI shows a
warning notification (it stays on screen for 15 seconds); the headless commands,
such as `killpy list --type conda`, write the warning to stderr.

## `pipx` packages do not appear

The `pipx` detector depends on:

```bash
pipx list --json
```

If `pipx` is unavailable or returns invalid output, the detector is skipped.

The same 60-second limit applies: if `pipx list --json` takes longer, `pipx`
packages are left out of the results and the same warning is shown, as a
notification in the interactive UI and on stderr for headless commands
(`killpy list --type pipx`).

## Deletion fails for tool-managed environments

`killpy` deletes some environments through their owning tool:

- Conda via `conda env remove --name ... --yes`
- `pipx` via `pipx uninstall ...`

If those commands fail on their own, `killpy` will surface the error.

## The TUI does not show caches or build artifacts

That is current behavior, not a broken install. Cache and artifact detection exists in the scanner and non-interactive CLI flows, but the TUI only renders environment results and a dedicated `pipx` tab today.

## `killpy clean` removed less than expected

`killpy clean` only removes `__pycache__` directories recursively under the target path. For broader cleanup, use `killpy list`, `killpy delete`, or `killpy stats` to inspect other detected cache and artifact types.
