"""Shared helpers for inspecting an environment's Python version and packages."""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from packaging.version import InvalidVersion, Version

from killpy import subprocess_utils
from killpy.files import get_total_size
from killpy.models import EnvironmentInfo, PackageInfo

logger = logging.getLogger(__name__)

_PYTHON_VERSION_TIMEOUT_SECONDS = 5

_METADATA_FIELDS: frozenset[str] = frozenset({"name", "version"})
_PYVENV_VERSION_KEYS: frozenset[str] = frozenset({"version", "version_info"})

_VERSION_INFO_FINAL_RE = re.compile(r"^(\d+\.\d+\.\d+)\.final\.\d+$")
_VERSION_INFO_PRE_RE = re.compile(r"^(\d+\.\d+\.\d+)\.(alpha|beta|candidate)\.(\d+)$")
_PRE_TAG_MAP: dict[str, str] = {"alpha": "a", "beta": "b", "candidate": "rc"}
_SIMPLE_VERSION_RE = re.compile(
    r"^(\d+\.\d+(?:\.\d+)?(?:\.?(?:a|b|rc|dev|post)\d+)?)(?:[+\s].*)?$"
)
_INTERPRETER_VERSION_RE = re.compile(r"Python\s+(\S+)")
_LIB_PYTHON_DIR_RE = re.compile(r"^python(\d+\.\d+)t?$")


# ---------------------------------------------------------------------------
# site-packages discovery & METADATA parsing
# ---------------------------------------------------------------------------


def _normalise_name(name: str) -> str:
    """Normalise a distribution name to a lowercase, underscore form."""
    return name.lower().replace("-", "_").replace(".", "_")


def _resolved_key(path: Path) -> Path:
    """Return a resolved dedup key for *path*, falling back to *path* on error."""
    try:
        return path.resolve()
    except OSError:
        return path


def _iter_site_package_candidates(env_path: Path) -> list[Path]:
    """Return candidate ``site-packages`` directories in deterministic order."""
    candidates: list[Path] = []

    for lib_name in ("lib", "lib64"):
        lib_dir = env_path / lib_name
        try:
            if not lib_dir.is_dir():
                continue
            children = sorted(lib_dir.iterdir(), key=lambda p: p.name)
        except OSError as exc:
            logger.debug("Cannot inspect %s: %s", lib_dir, exc)
            continue
        for child in children:
            sp = child / "site-packages"
            try:
                if sp.is_dir():
                    candidates.append(sp)
            except OSError as exc:
                logger.debug("Cannot inspect %s: %s", sp, exc)

    win_sp = env_path / "Lib" / "site-packages"
    try:
        if win_sp.is_dir():
            candidates.append(win_sp)
    except OSError as exc:
        logger.debug("Cannot inspect %s: %s", win_sp, exc)

    return candidates


def _site_packages(env_path: Path) -> list[Path]:
    """Return all unique ``site-packages`` directories found inside *env_path*.

    Supports Unix layouts (``lib/python3.x/site-packages`` and
    ``lib64/python3.x/site-packages``) and the Windows layout
    (``Lib/site-packages``).
    """
    result: list[Path] = []
    seen: set[Path] = set()
    for sp in _iter_site_package_candidates(env_path):
        key = _resolved_key(sp)
        if key in seen:
            continue
        seen.add(key)
        result.append(sp)
    return result


def _read_metadata_fields(metadata_path: Path) -> tuple[str | None, str | None]:
    """Read ``Name`` and ``Version`` headers from *metadata_path* in one pass."""
    found: dict[str, str] = {}
    try:
        with metadata_path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if not line.strip():
                    break
                key, sep, value = line.partition(":")
                stripped = value.strip()
                if sep and stripped and key.lower() in _METADATA_FIELDS:
                    found.setdefault(key.lower(), stripped)
                    if len(found) == len(_METADATA_FIELDS):
                        break
    except OSError as exc:
        logger.debug("Cannot read metadata file %s: %s", metadata_path, exc)
        return None, None
    return found.get("name"), found.get("version")


def _read_metadata_field(metadata_path: Path, field: str) -> str | None:
    """Return the value of a single RFC 822-style *field* from *metadata_path*."""
    target = field.lower()
    try:
        with metadata_path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if not line.strip():
                    break
                key, sep, value = line.partition(":")
                if sep and key.lower() == target:
                    stripped = value.strip()
                    if stripped:
                        return stripped
    except OSError as exc:
        logger.debug("Cannot read metadata file %s: %s", metadata_path, exc)
    return None


def _iter_dist_info_metadata(site_packages_dir: Path) -> list[Path]:
    """Return valid ``*.dist-info/METADATA`` file paths under *site_packages_dir*."""
    try:
        dist_infos = sorted(site_packages_dir.glob("*.dist-info"), key=lambda p: p.name)
    except OSError as exc:
        logger.debug("Cannot scan site-packages %s: %s", site_packages_dir, exc)
        return []

    metadata_files: list[Path] = []
    for dist_info in dist_infos:
        metadata = dist_info / "METADATA"
        try:
            if dist_info.is_dir() and metadata.is_file():
                metadata_files.append(metadata)
        except OSError as exc:
            logger.debug("Skipping metadata path %s: %s", metadata, exc)
    return metadata_files


def _prefer_newer(existing: PackageInfo, candidate: PackageInfo) -> PackageInfo:
    """Return the newer of two duplicate distributions for the same package."""
    try:
        existing_ver = Version(existing.version)
        candidate_ver = Version(candidate.version)
    except InvalidVersion:
        return candidate
    if candidate_ver > existing_ver:
        return candidate
    return existing


def read_installed_packages(env_path: Path) -> list[PackageInfo]:
    """Return installed distributions in *env_path*, sorted by package name."""
    by_norm: dict[str, PackageInfo] = {}
    for sp in _site_packages(env_path):
        for metadata in _iter_dist_info_metadata(sp):
            name, version = _read_metadata_fields(metadata)
            if not name or not version:
                continue
            pkg = PackageInfo(name=name, version=version)
            norm = _normalise_name(name)
            existing = by_norm.get(norm)
            by_norm[norm] = pkg if existing is None else _prefer_newer(existing, pkg)
    return sorted(by_norm.values(), key=lambda pkg: (pkg.name.lower(), pkg.name))


def installed_packages(env_path: Path) -> dict[str, str]:
    """Return ``{normalised_name: version}`` for every package installed in *env_path*.

    Reads ``*.dist-info/METADATA`` files from all site-packages directories
    found under the environment root.  Non-venv paths (e.g. conda envs created
    with ``--prefix``) are supported as long as they follow the same layout.
    """
    return {
        _normalise_name(pkg.name): pkg.version
        for pkg in read_installed_packages(env_path)
    }


# ---------------------------------------------------------------------------
# Python version detection (4-stage chain: static metadata -> probe -> lib dir)
# ---------------------------------------------------------------------------


def _normalise_version_string(raw: str) -> str | None:
    """Normalise a raw Python version string, or return ``None`` if invalid."""
    text = raw.strip()
    if not text:
        return None

    final_match = _VERSION_INFO_FINAL_RE.match(text)
    if final_match:
        return final_match.group(1)

    pre_match = _VERSION_INFO_PRE_RE.match(text)
    if pre_match:
        tag = _PRE_TAG_MAP[pre_match.group(2)]
        return f"{pre_match.group(1)}{tag}{pre_match.group(3)}"

    simple_match = _SIMPLE_VERSION_RE.match(text)
    if simple_match:
        return simple_match.group(1)

    return None


def _parse_pyvenv_cfg_version(env_path: Path) -> str | None:
    """Extract the Python version from ``pyvenv.cfg``, if present."""
    cfg = env_path / "pyvenv.cfg"
    try:
        if not cfg.is_file():
            return None
        lines = cfg.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        logger.debug("Cannot read %s: %s", cfg, exc)
        return None

    parsed: dict[str, str] = {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep:
            continue
        key_lower = key.strip().lower()
        if key_lower in _PYVENV_VERSION_KEYS and key_lower not in parsed:
            normalised = _normalise_version_string(value)
            if normalised is not None:
                parsed[key_lower] = normalised

    return parsed.get("version") or parsed.get("version_info")


def _read_conda_python_version(env_path: Path) -> str | None:
    """Extract the Python version from ``conda-meta/python-*.json``, if present."""
    conda_meta = env_path / "conda-meta"
    try:
        if not conda_meta.is_dir():
            return None
        meta_files = sorted(conda_meta.glob("python-*.json"), key=lambda p: p.name)
    except OSError as exc:
        logger.debug("Cannot inspect %s: %s", conda_meta, exc)
        return None

    for meta_file in meta_files:
        try:
            if not meta_file.is_file():
                continue
            data = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            logger.debug("Cannot parse conda metadata %s: %s", meta_file, exc)
            continue
        if isinstance(data, dict) and data.get("name") == "python":
            raw_version = data.get("version")
            if isinstance(raw_version, str):
                normalised = _normalise_version_string(raw_version)
                if normalised is not None:
                    return normalised
    return None


def _is_executable_file(candidate: Path) -> bool:
    """Return ``True`` if *candidate* is an executable file on the current platform."""
    try:
        if not candidate.is_file():
            return False
    except OSError as exc:
        logger.debug("Cannot stat interpreter %s: %s", candidate, exc)
        return False
    return sys.platform == "win32" or os.access(candidate, os.X_OK)


def _probe_interpreter_version(env_path: Path) -> str | None:
    """Run the environment's Python binary with ``--version`` under a timeout."""
    try:
        base_dir = env_path.resolve()
    except OSError:
        base_dir = env_path.absolute()

    if sys.platform == "win32":
        candidates = (base_dir / "Scripts" / "python.exe", base_dir / "python.exe")
    else:
        candidates = (base_dir / "bin" / "python3", base_dir / "bin" / "python")

    for candidate in candidates:
        if not _is_executable_file(candidate):
            continue
        try:
            result = subprocess_utils.run_with_timeout(
                [str(candidate), "--version"],
                timeout=_PYTHON_VERSION_TIMEOUT_SECONDS,
                check=False,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
            logger.debug("Interpreter probe failed for %s: %s", candidate, exc)
            continue
        if result.returncode != 0:
            continue
        combined = f"{result.stdout}\n{result.stderr}"
        match = _INTERPRETER_VERSION_RE.search(combined)
        if match:
            normalised = _normalise_version_string(match.group(1))
            if normalised is not None:
                return normalised
    return None


def _infer_version_from_lib_dir(env_path: Path) -> str | None:
    """Infer ``X.Y`` from ``lib/pythonX.Y`` or ``lib64/pythonX.Y`` directory names."""
    for lib_name in ("lib", "lib64"):
        lib_dir = env_path / lib_name
        try:
            if not lib_dir.is_dir():
                continue
            children = sorted(lib_dir.iterdir(), key=lambda p: p.name)
        except OSError as exc:
            logger.debug("Cannot inspect %s: %s", lib_dir, exc)
            continue
        for child in children:
            match = _LIB_PYTHON_DIR_RE.match(child.name)
            if match is None:
                continue
            try:
                if child.is_dir():
                    return match.group(1)
            except OSError as exc:
                logger.debug("Cannot inspect %s: %s", child, exc)
    return None


def detect_python_version(env_path: Path) -> str | None:
    """Detect the Python version of *env_path* using static metadata first."""
    for probe in (
        _parse_pyvenv_cfg_version,
        _read_conda_python_version,
        _probe_interpreter_version,
        _infer_version_from_lib_dir,
    ):
        version = probe(env_path)
        if version is not None:
            return version
    return None


# ---------------------------------------------------------------------------
# High-level environment inspection
# ---------------------------------------------------------------------------


def inspect_environment(env_path: Path) -> EnvironmentInfo:
    """Inspect a single environment directory and return an :class:`EnvironmentInfo`."""
    if not env_path.exists():
        raise FileNotFoundError(f"Environment path does not exist: {env_path}")
    if not env_path.is_dir():
        raise NotADirectoryError(f"Environment path is not a directory: {env_path}")

    stat = env_path.stat()
    last_modified = datetime.fromtimestamp(stat.st_mtime, tz=UTC)
    size_bytes = get_total_size(env_path)
    resolved = _resolved_key(env_path)
    name = resolved.name or str(resolved)
    python_version = detect_python_version(env_path)
    packages = read_installed_packages(env_path)

    return EnvironmentInfo(
        path=env_path,
        name=name,
        python_version=python_version,
        last_modified=last_modified,
        size_bytes=size_bytes,
        packages=packages,
    )
