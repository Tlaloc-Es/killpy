"""Unit tests for ``killpy.env_info`` and the ``EnvironmentInfo`` models."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from killpy.env_info import (
    _infer_version_from_lib_dir,
    _normalise_version_string,
    _parse_pyvenv_cfg_version,
    _probe_interpreter_version,
    _read_conda_python_version,
    _read_metadata_field,
    _read_metadata_fields,
    _site_packages,
    detect_python_version,
    inspect_environment,
    installed_packages,
    read_installed_packages,
)
from killpy.models import EnvironmentInfo, PackageInfo

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_dist_info(
    site_packages: Path,
    name: str,
    version: str,
    *,
    dir_name: str | None = None,
    content: str | None = None,
) -> Path:
    """Create a ``*.dist-info/METADATA`` fixture inside *site_packages*."""
    dist_info = site_packages / (dir_name or f"{name}-{version}.dist-info")
    dist_info.mkdir(parents=True, exist_ok=True)
    metadata = dist_info / "METADATA"
    metadata.write_text(
        content
        if content is not None
        else f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n\nBody text\n",
        encoding="utf-8",
    )
    return metadata


# ---------------------------------------------------------------------------
# Data models & serialisation
# ---------------------------------------------------------------------------


class TestModels:
    def test_package_info_to_dict(self) -> None:
        pkg = PackageInfo(name="scikit-learn", version="1.5.2")
        assert pkg.to_dict() == {"name": "scikit-learn", "version": "1.5.2"}

    def test_environment_info_properties_and_to_dict_in_cwd(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        env_dir = tmp_path / "proj" / ".venv"
        env_dir.mkdir(parents=True)
        ts = datetime(2026, 4, 2, 10, 0, 0, tzinfo=UTC)
        info = EnvironmentInfo(
            path=env_dir,
            name=".venv",
            python_version="3.12.7",
            last_modified=ts,
            size_bytes=2 * 1024 * 1024,
            packages=[
                PackageInfo(name="click", version="8.1.8"),
                PackageInfo(name="requests", version="2.32.3"),
            ],
        )

        assert info.size_human == "2.00 MB"
        assert info.last_modified_str == "02/04/2026"
        assert info.package_count == 2

        payload = info.to_dict()
        assert set(payload.keys()) == {
            "path",
            "absolute_path",
            "name",
            "python_version",
            "last_modified",
            "size_bytes",
            "size_human",
            "package_count",
            "packages",
        }
        assert payload["path"] == str(Path("proj") / ".venv")
        assert payload["absolute_path"] == str(env_dir.resolve())
        assert payload["name"] == ".venv"
        assert payload["python_version"] == "3.12.7"
        assert payload["last_modified"] == ts.isoformat()
        assert payload["size_bytes"] == 2 * 1024 * 1024
        assert payload["size_human"] == "2.00 MB"
        assert payload["package_count"] == 2
        assert payload["packages"] == [
            {"name": "click", "version": "8.1.8"},
            {"name": "requests", "version": "2.32.3"},
        ]

    def test_environment_info_to_dict_outside_cwd_and_empty(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        other_dir = tmp_path / "cwd_dir"
        other_dir.mkdir()
        env_dir = tmp_path / "elsewhere" / ".venv"
        env_dir.mkdir(parents=True)
        monkeypatch.chdir(other_dir)

        info = EnvironmentInfo(
            path=env_dir,
            name=".venv",
            python_version=None,
            last_modified=datetime(2026, 4, 2, tzinfo=UTC),
            size_bytes=512,
        )

        payload = info.to_dict()
        assert payload["path"] == str(env_dir.resolve())
        assert payload["absolute_path"] == str(env_dir.resolve())
        assert payload["python_version"] is None
        assert payload["package_count"] == 0
        assert payload["packages"] == []

    def test_environment_info_to_dict_resolve_oserror_fallback(
        self, tmp_path: Path
    ) -> None:
        env_dir = tmp_path / ".venv"
        info = EnvironmentInfo(
            path=env_dir,
            name=".venv",
            python_version=None,
            last_modified=datetime(2026, 4, 2, tzinfo=UTC),
            size_bytes=0,
        )
        with patch.object(Path, "resolve", side_effect=OSError("boom")):
            payload = info.to_dict()
        assert payload["path"] == str(env_dir)
        assert payload["absolute_path"] == str(env_dir)


# ---------------------------------------------------------------------------
# Version string normalisation
# ---------------------------------------------------------------------------


class TestNormaliseVersionString:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("3.12.7", "3.12.7"),
            ("  3.11  ", "3.11"),
            ("3.13.0rc1", "3.13.0rc1"),
            ("3.12.7+freethreaded", "3.12.7"),
            ("3.12.4.final.0", "3.12.4"),
            ("3.13.0.alpha.1", "3.13.0a1"),
            ("3.13.0.beta.2", "3.13.0b2"),
            ("3.13.0.candidate.1", "3.13.0rc1"),
        ],
    )
    def test_valid_versions(self, raw: str, expected: str) -> None:
        assert _normalise_version_string(raw) == expected

    @pytest.mark.parametrize("raw", ["", "   ", "not-a-version", "v3.12", "3"])
    def test_invalid_versions_return_none(self, raw: str) -> None:
        assert _normalise_version_string(raw) is None


# ---------------------------------------------------------------------------
# 4-stage Python version detection
# ---------------------------------------------------------------------------


class TestDetectPythonVersion:
    def test_pyvenv_cfg_standard_version_skips_subprocess(self, tmp_path: Path) -> None:
        (tmp_path / "pyvenv.cfg").write_text(
            "# comment\n\nhome = /usr/bin\nversion = 3.12.7\n",
            encoding="utf-8",
        )
        with patch("killpy.env_info.subprocess_utils.run_with_timeout") as mock_run:
            assert detect_python_version(tmp_path) == "3.12.7"
        mock_run.assert_not_called()

    def test_pyvenv_cfg_virtualenv_version_info(self, tmp_path: Path) -> None:
        (tmp_path / "pyvenv.cfg").write_text(
            "implementation = CPython\nversion_info = 3.12.4.final.0\n",
            encoding="utf-8",
        )
        assert _parse_pyvenv_cfg_version(tmp_path) == "3.12.4"

    def test_pyvenv_cfg_uv_version_info(self, tmp_path: Path) -> None:
        (tmp_path / "pyvenv.cfg").write_text(
            "uv = 0.6.0\nversion_info = 3.12.7\n",
            encoding="utf-8",
        )
        assert _parse_pyvenv_cfg_version(tmp_path) == "3.12.7"

    def test_pyvenv_cfg_no_spaces_and_invalid_version_fallback(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "pyvenv.cfg").write_text(
            "malformed line without equals\n"
            "version=not-a-version\n"
            "version_info=3.11.9\n",
            encoding="utf-8",
        )
        assert _parse_pyvenv_cfg_version(tmp_path) == "3.11.9"

    def test_pyvenv_cfg_duplicate_empty_key_preserves_first_valid(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "pyvenv.cfg").write_text(
            "version = 3.12.7\nversion = \n",
            encoding="utf-8",
        )
        assert _parse_pyvenv_cfg_version(tmp_path) == "3.12.7"

    def test_pyvenv_cfg_directory_is_ignored(self, tmp_path: Path) -> None:
        (tmp_path / "pyvenv.cfg").mkdir()
        assert _parse_pyvenv_cfg_version(tmp_path) is None

    def test_pyvenv_cfg_read_oserror_returns_none(self, tmp_path: Path) -> None:
        cfg = tmp_path / "pyvenv.cfg"
        cfg.write_text("version = 3.12.7\n", encoding="utf-8")
        with patch.object(Path, "read_text", side_effect=OSError("denied")):
            assert _parse_pyvenv_cfg_version(tmp_path) is None

    def test_conda_meta_reads_python_package_and_skips_others(
        self, tmp_path: Path
    ) -> None:
        meta_dir = tmp_path / "conda-meta"
        meta_dir.mkdir()
        (meta_dir / "python-broken.json").write_text("{not-json", encoding="utf-8")
        (meta_dir / "python-dateutil-2.9.0.json").write_text(
            '{"name": "python-dateutil", "version": "2.9.0"}',
            encoding="utf-8",
        )
        (meta_dir / "python-dir.json").mkdir()
        (meta_dir / "python-3.11.8-h1234.json").write_text(
            '{"name": "python", "version": "3.11.8"}',
            encoding="utf-8",
        )
        with patch("killpy.env_info.subprocess_utils.run_with_timeout") as mock_run:
            assert detect_python_version(tmp_path) == "3.11.8"
        mock_run.assert_not_called()

    def test_conda_meta_oserror_returns_none(self, tmp_path: Path) -> None:
        (tmp_path / "conda-meta").mkdir()
        with patch.object(Path, "glob", side_effect=OSError("denied")):
            assert _read_conda_python_version(tmp_path) is None

    def test_conda_meta_ignores_non_string_or_invalid_version(
        self, tmp_path: Path
    ) -> None:
        meta_dir = tmp_path / "conda-meta"
        meta_dir.mkdir()
        (meta_dir / "python-1.json").write_text(
            '{"name": "python", "version": 312}', encoding="utf-8"
        )
        (meta_dir / "python-2.json").write_text(
            '{"name": "python", "version": "invalid"}', encoding="utf-8"
        )
        assert _read_conda_python_version(tmp_path) is None

    def test_probe_ignores_unparseable_output_and_stat_oserror(
        self, tmp_path: Path
    ) -> None:
        py_exe = tmp_path / "python.exe"
        py_exe.write_bytes(b"")
        bad_outputs = [
            MagicMock(returncode=0, stdout="no version here\n", stderr=""),
            MagicMock(returncode=0, stdout="Python invalid\n", stderr=""),
        ]
        for out in bad_outputs:
            with (
                patch("killpy.env_info.sys.platform", "win32"),
                patch(
                    "killpy.env_info.subprocess_utils.run_with_timeout",
                    return_value=out,
                ),
            ):
                assert _probe_interpreter_version(tmp_path) is None

        with (
            patch("killpy.env_info.sys.platform", "win32"),
            patch.object(Path, "is_file", side_effect=OSError("stat failed")),
        ):
            assert _probe_interpreter_version(tmp_path) is None

    def test_infer_version_from_lib_dir_oserror_returns_none(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "lib" / "python3.12").mkdir(parents=True)
        with patch.object(Path, "iterdir", side_effect=OSError("denied")):
            assert _infer_version_from_lib_dir(tmp_path) is None

    def test_probe_windows_relative_dot_uses_absolute_command_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        py_exe = tmp_path / "python.exe"
        py_exe.write_bytes(b"")

        completed = MagicMock(returncode=0, stdout="Python 3.12.7\n", stderr="")
        with (
            patch("killpy.env_info.sys.platform", "win32"),
            patch(
                "killpy.env_info.subprocess_utils.run_with_timeout",
                return_value=completed,
            ) as mock_run,
        ):
            version = _probe_interpreter_version(Path("."))

        assert version == "3.12.7"
        cmd = mock_run.call_args[0][0]
        assert Path(cmd[0]).is_absolute()
        assert cmd[0] == str(py_exe.resolve())
        assert cmd[1:] == ["--version"]

    def test_probe_windows_prefers_scripts_python_and_falls_back_to_root(
        self, tmp_path: Path
    ) -> None:
        scripts_py = tmp_path / "Scripts" / "python.exe"
        scripts_py.parent.mkdir(parents=True)
        scripts_py.write_bytes(b"")
        root_py = tmp_path / "python.exe"
        root_py.write_bytes(b"")

        calls: list[list[str]] = []

        def fake_run(cmd: list[str], **_kwargs: object) -> MagicMock:
            calls.append(cmd)
            if len(calls) == 1:
                return MagicMock(returncode=1, stdout="", stderr="broken")
            return MagicMock(returncode=0, stdout="", stderr="Python 2.7.18\n")

        with (
            patch("killpy.env_info.sys.platform", "win32"),
            patch(
                "killpy.env_info.subprocess_utils.run_with_timeout",
                side_effect=fake_run,
            ),
        ):
            assert _probe_interpreter_version(tmp_path) == "2.7.18"

        assert len(calls) == 2
        assert calls[0][0] == str(scripts_py.resolve())
        assert calls[1][0] == str(root_py.resolve())

    def test_probe_whitespace_stdout_does_not_hide_stderr_version(
        self, tmp_path: Path
    ) -> None:
        py_exe = tmp_path / "python.exe"
        py_exe.write_bytes(b"")
        completed = MagicMock(returncode=0, stdout="\n", stderr="Python 3.12.7\n")
        with (
            patch("killpy.env_info.sys.platform", "win32"),
            patch(
                "killpy.env_info.subprocess_utils.run_with_timeout",
                return_value=completed,
            ),
        ):
            assert _probe_interpreter_version(tmp_path) == "3.12.7"

    def test_probe_posix_checks_x_ok_and_falls_back_from_python3_to_python(
        self, tmp_path: Path
    ) -> None:
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        py3 = bin_dir / "python3"
        py = bin_dir / "python"
        py3.write_text("", encoding="utf-8")
        py.write_text("", encoding="utf-8")

        def fake_access(path: Path, _mode: int) -> bool:
            return path.name == "python"

        completed = MagicMock(returncode=0, stdout="Python 3.11.6\n", stderr="")
        with (
            patch("killpy.env_info.sys.platform", "linux"),
            patch("killpy.env_info.os.access", side_effect=fake_access),
            patch(
                "killpy.env_info.subprocess_utils.run_with_timeout",
                return_value=completed,
            ) as mock_run,
        ):
            assert _probe_interpreter_version(tmp_path) == "3.11.6"

        assert mock_run.call_count == 1
        assert mock_run.call_args[0][0][0] == str(py.resolve())

    def test_probe_timeout_and_oserror_fall_back_to_lib_dir(
        self, tmp_path: Path
    ) -> None:
        scripts_py = tmp_path / "Scripts" / "python.exe"
        scripts_py.parent.mkdir(parents=True)
        scripts_py.write_bytes(b"")
        root_py = tmp_path / "python.exe"
        root_py.write_bytes(b"")
        (tmp_path / "lib" / "python3.12" / "site-packages").mkdir(parents=True)

        side_effects = [
            subprocess.TimeoutExpired(cmd=[str(scripts_py), "--version"], timeout=5),
            OSError("cannot execute"),
        ]
        with (
            patch("killpy.env_info.sys.platform", "win32"),
            patch(
                "killpy.env_info.subprocess_utils.run_with_timeout",
                side_effect=side_effects,
            ),
        ):
            assert detect_python_version(tmp_path) == "3.12"

    def test_probe_resolve_oserror_uses_absolute(self, tmp_path: Path) -> None:
        py_exe = tmp_path / "python.exe"
        py_exe.write_bytes(b"")
        completed = MagicMock(returncode=0, stdout="Python 3.12.1\n", stderr="")
        with (
            patch("killpy.env_info.sys.platform", "win32"),
            patch.object(Path, "resolve", side_effect=OSError("no resolve")),
            patch(
                "killpy.env_info.subprocess_utils.run_with_timeout",
                return_value=completed,
            ) as mock_run,
        ):
            assert _probe_interpreter_version(tmp_path) == "3.12.1"
        assert Path(mock_run.call_args[0][0][0]).is_absolute()

    def test_infer_version_from_lib_dir_variants(self, tmp_path: Path) -> None:
        env1 = tmp_path / "env1"
        (env1 / "lib" / "python3.13t" / "site-packages").mkdir(parents=True)
        assert _infer_version_from_lib_dir(env1) == "3.13"

        env2 = tmp_path / "env2"
        (env2 / "lib64" / "python3.11").mkdir(parents=True)
        assert _infer_version_from_lib_dir(env2) == "3.11"

        env3 = tmp_path / "env3"
        (env3 / "lib").mkdir(parents=True)
        (env3 / "lib" / "python3.12").write_text("file not dir", encoding="utf-8")
        assert _infer_version_from_lib_dir(env3) is None

    def test_empty_directory_returns_none(self, tmp_path: Path) -> None:
        assert detect_python_version(tmp_path) is None


# ---------------------------------------------------------------------------
# site-packages & installed packages
# ---------------------------------------------------------------------------


class TestReadInstalledPackages:
    def test_supports_unix_lib_lib64_and_windows_layouts(self, tmp_path: Path) -> None:
        sp_lib = tmp_path / "lib" / "python3.12" / "site-packages"
        sp_lib64 = tmp_path / "lib64" / "python3.12" / "site-packages"
        sp_win = tmp_path / "Lib" / "site-packages"
        for sp in (sp_lib, sp_lib64, sp_win):
            sp.mkdir(parents=True)

        _make_dist_info(sp_lib, "PyYAML", "6.0.2")
        _make_dist_info(sp_lib64, "scikit-learn", "1.5.2")
        _make_dist_info(sp_win, "click", "8.1.8")

        pkgs = read_installed_packages(tmp_path)
        assert [(p.name, p.version) for p in pkgs] == [
            ("click", "8.1.8"),
            ("PyYAML", "6.0.2"),
            ("scikit-learn", "1.5.2"),
        ]
        assert installed_packages(tmp_path) == {
            "click": "8.1.8",
            "pyyaml": "6.0.2",
            "scikit_learn": "1.5.2",
        }

    def test_deduplicates_lib64_resolving_to_same_dir_as_lib(
        self, tmp_path: Path
    ) -> None:
        sp_lib = tmp_path / "lib" / "python3.12" / "site-packages"
        sp_lib64 = tmp_path / "lib64" / "python3.12" / "site-packages"
        sp_lib.mkdir(parents=True)
        sp_lib64.mkdir(parents=True)

        real_resolve = Path.resolve

        def fake_resolve(self: Path, strict: bool = False) -> Path:
            if self == sp_lib64:
                return real_resolve(sp_lib, strict=strict)
            return real_resolve(self, strict=strict)

        with patch.object(Path, "resolve", fake_resolve):
            dirs = _site_packages(tmp_path)

        assert dirs == [sp_lib]

    def test_duplicate_dist_info_keeps_newer_or_deterministic_fallback(
        self, tmp_path: Path
    ) -> None:
        sp = tmp_path / "lib" / "python3.12" / "site-packages"
        sp.mkdir(parents=True)

        # Older and newer valid versions -> keeps newer.
        _make_dist_info(sp, "requests", "2.28.0")
        _make_dist_info(sp, "Requests", "2.32.3")

        # Equal versions -> keeps existing (first in sorted order).
        _make_dist_info(sp, "alpha-pkg", "1.0.0", dir_name="a_first-1.0.0.dist-info")
        _make_dist_info(sp, "Alpha_Pkg", "1.0.0", dir_name="b_second-1.0.0.dist-info")

        # InvalidVersion -> deterministically keeps later entry.
        _make_dist_info(sp, "weird", "not-pep440-a", dir_name="weird_1.dist-info")
        _make_dist_info(sp, "weird", "not-pep440-b", dir_name="weird_2.dist-info")

        pkgs = read_installed_packages(tmp_path)
        by_lower = {p.name.lower().replace("-", "_"): p for p in pkgs}
        assert by_lower["requests"] == PackageInfo(name="Requests", version="2.32.3")
        assert by_lower["alpha_pkg"] == PackageInfo(name="alpha-pkg", version="1.0.0")
        assert by_lower["weird"] == PackageInfo(name="weird", version="not-pep440-b")

    def test_skips_non_dir_dist_info_missing_metadata_and_incomplete_headers(
        self, tmp_path: Path
    ) -> None:
        sp = tmp_path / "lib" / "python3.12" / "site-packages"
        sp.mkdir(parents=True)
        (sp / "not_a_dir-1.0.dist-info").write_text("oops", encoding="utf-8")
        (sp / "no_meta-1.0.dist-info").mkdir()
        _make_dist_info(sp, "no-version", "1.0", content="Name: no-version\n\n")
        _make_dist_info(sp, "no-name", "1.0", content="Version: 1.0\n\n")
        # Invalid UTF-8 bytes in metadata should be decoded with errors="replace".
        bad_dir = sp / "utf8bad-1.0.dist-info"
        bad_dir.mkdir()
        (bad_dir / "METADATA").write_bytes(
            b"Name: utf8bad\nSummary: bad \xff byte\nVersion: 1.0.0\n\n"
        )

        pkgs = read_installed_packages(tmp_path)
        assert pkgs == [PackageInfo(name="utf8bad", version="1.0.0")]

    def test_metadata_case_insensitive_duplicate_and_folded_continuation_safe(
        self, tmp_path: Path
    ) -> None:
        meta = tmp_path / "METADATA"
        meta.write_text(
            "Metadata-Version: 2.1\n"
            "Summary: first line\n"
            "    Name: fake-from-folded-line\n"
            "    Version: 0.0.0\n"
            "Name:\n"
            "name: Real-Pkg\n"
            "NAME: Ignored-Second\n"
            "VERSION: 4.5.6\n"
            "Version: 9.9.9\n"
            "\n"
            "Name: Body-Ignored\n"
            "Version: 8.8.8\n",
            encoding="utf-8",
        )
        assert _read_metadata_fields(meta) == ("Real-Pkg", "4.5.6")
        assert _read_metadata_field(meta, "Name") == "Real-Pkg"
        assert _read_metadata_field(meta, "Version") == "4.5.6"
        assert _read_metadata_field(meta, "Missing") is None

    def test_oserror_during_scan_or_read_degrades_silently(
        self, tmp_path: Path
    ) -> None:
        sp = tmp_path / "lib" / "python3.12" / "site-packages"
        sp.mkdir(parents=True)
        meta = _make_dist_info(sp, "click", "8.1.8")

        with patch.object(Path, "open", side_effect=OSError("permission denied")):
            assert _read_metadata_fields(meta) == (None, None)
            assert _read_metadata_field(meta, "Name") is None

        with patch.object(Path, "glob", side_effect=OSError("permission denied")):
            assert read_installed_packages(tmp_path) == []

        with patch.object(Path, "iterdir", side_effect=OSError("permission denied")):
            assert _site_packages(tmp_path) == []


# ---------------------------------------------------------------------------
# inspect_environment
# ---------------------------------------------------------------------------


class TestInspectEnvironment:
    def test_inspect_complete_venv(self, tmp_path: Path) -> None:
        env_dir = tmp_path / ".venv"
        sp = env_dir / "lib" / "python3.12" / "site-packages"
        sp.mkdir(parents=True)
        (env_dir / "pyvenv.cfg").write_text("version = 3.12.7\n", encoding="utf-8")
        _make_dist_info(sp, "requests", "2.32.3")
        _make_dist_info(sp, "click", "8.1.8")

        info = inspect_environment(env_dir)

        assert info.path == env_dir
        assert info.name == ".venv"
        assert info.python_version == "3.12.7"
        assert info.size_bytes > 0
        assert info.last_modified.tzinfo is UTC
        assert [(p.name, p.version) for p in info.packages] == [
            ("click", "8.1.8"),
            ("requests", "2.32.3"),
        ]

    def test_missing_path_raises_file_not_found(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            inspect_environment(tmp_path / "does-not-exist")

    def test_file_path_raises_not_a_directory(self, tmp_path: Path) -> None:
        regular_file = tmp_path / "file.txt"
        regular_file.write_text("hello", encoding="utf-8")
        with pytest.raises(NotADirectoryError):
            inspect_environment(regular_file)
