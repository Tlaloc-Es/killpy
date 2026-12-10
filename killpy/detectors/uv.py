"""Detector for disk space owned by uv itself (tool envs and Pythons)."""

from __future__ import annotations

import logging
import os
import platform
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from killpy.detectors.base import AbstractDetector
from killpy.files import get_total_size
from killpy.models import Environment

logger = logging.getLogger(__name__)

#: Guard for the ``uv ... dir`` probes; uv answers instantly, so anything
#: slower means a wedged installation we should not wait on.
_UV_CLI_TIMEOUT_SECONDS = 15


def _uv_data_dirs() -> tuple[Path, ...]:
    """Return uv's persistent-data directory candidates, newest layout first.

    uv follows XDG on Linux/macOS (``$XDG_DATA_HOME/uv`` or
    ``~/.local/share/uv``) and the Known Folder scheme on Windows
    (``%APPDATA%\\uv``).  Recent releases nest the data under ``data/``, so
    both layouts are listed.
    """
    if platform.system() == "Windows":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    else:
        xdg = os.environ.get("XDG_DATA_HOME")
        base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    root = base / "uv"
    return (root / "data", root)


def _uv_cli_dir(*args: str) -> Path | None:
    """Ask uv itself where one of its directories lives, or ``None``."""
    try:
        result = subprocess.run(
            ["uv", *args],
            capture_output=True,
            text=True,
            timeout=_UV_CLI_TIMEOUT_SECONDS,
            check=True,
        )
    except (FileNotFoundError, subprocess.SubprocessError, OSError) as exc:
        logger.debug("uv %s failed: %s", " ".join(args), exc)
        return None
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    return Path(lines[-1]) if lines else None


def _uv_candidate_dirs() -> tuple[Path, ...]:
    """Subprocess-free directory candidates, used by ``can_handle()``."""
    dirs: list[Path] = []
    for name in ("UV_TOOL_DIR", "UV_PYTHON_INSTALL_DIR"):
        override = os.environ.get(name)
        if override:
            dirs.append(Path(override))
    for base in _uv_data_dirs():
        dirs.extend((base / "tools", base / "python"))
    return tuple(dirs)


def _uv_tools_dir() -> Path:
    override = os.environ.get("UV_TOOL_DIR")
    if override:
        return Path(override)
    from_cli = _uv_cli_dir("tool", "dir")
    if from_cli is not None:
        return from_cli
    candidates = tuple(base / "tools" for base in _uv_data_dirs())
    return next((path for path in candidates if path.is_dir()), candidates[-1])


def _uv_python_dir() -> Path:
    override = os.environ.get("UV_PYTHON_INSTALL_DIR")
    if override:
        return Path(override)
    from_cli = _uv_cli_dir("python", "dir")
    if from_cli is not None:
        return from_cli
    candidates = tuple(base / "python" for base in _uv_data_dirs())
    return next((path for path in candidates if path.is_dir()), candidates[-1])


class UvDetector(AbstractDetector):
    """Detects environments managed by uv itself.

    Covers:

    * Tool environments installed with ``uv tool install`` (uv's pipx
      equivalent).  Marked ``managed_by="uv"`` so deletion goes through
      ``uv tool uninstall`` and the executable shims are cleaned up too.
    * Python versions installed with ``uv python install``.

    Their locations come from ``uv tool dir`` / ``uv python dir`` so uv's
    per-platform data directory is always honoured — ``~/.local/share/uv``
    on Linux/macOS, ``%APPDATA%\\uv`` on Windows — with a filesystem
    fallback that also accepts the older flat layout and the newer
    ``data/``-nested one.

    ``UV_TOOL_DIR``, ``UV_PYTHON_INSTALL_DIR``, ``XDG_DATA_HOME`` and
    ``APPDATA`` are honoured.  Project virtualenvs created by ``uv venv`` / ``uv sync``
    are regular ``pyvenv.cfg`` environments reported by
    :class:`~killpy.detectors.venv.VenvDetector`, and the global uv cache
    is reported by the cache detector.  The scan *path* argument is
    ignored.
    """

    name = "uv"
    required_tool = "uv"  # tool-or-directory contract

    def _candidate_dirs(self) -> tuple[Path, ...]:
        # ...or one of its tool/python data directories exists.  Kept
        # subprocess-free so ``can_handle()`` stays a cheap gate.
        return _uv_candidate_dirs()

    def detect(self, path: Path) -> list[Environment]:  # noqa: ARG002
        envs: list[Environment] = []
        envs.extend(self._scan_dir(_uv_tools_dir(), managed_by="uv"))
        envs.extend(self._scan_dir(_uv_python_dir(), managed_by=None))
        return envs

    @staticmethod
    def _scan_dir(root: Path, managed_by: str | None) -> list[Environment]:
        if not root.exists():
            return []
        envs: list[Environment] = []
        try:
            for env_dir in root.iterdir():
                if not env_dir.is_dir():
                    continue
                try:
                    stat = env_dir.stat()
                    size = get_total_size(env_dir)
                    mtime = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
                    envs.append(
                        Environment(
                            path=env_dir,
                            name=env_dir.name,
                            type="uv",
                            last_modified=mtime,
                            size_bytes=size,
                            managed_by=managed_by,
                        )
                    )
                except (FileNotFoundError, OSError) as exc:
                    logger.debug("Skipping uv entry %s: %s", env_dir, exc)
        except OSError as exc:
            logger.error("Cannot inspect uv dir %s: %s", root, exc)
        return envs
