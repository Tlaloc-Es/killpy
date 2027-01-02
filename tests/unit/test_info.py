"""Unit tests for the ``killpy info`` CLI subcommand."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from killpy.__main__ import cli


def _make_venv(
    env_dir: Path,
    *,
    python_version: str | None = "3.12.7",
    packages: list[tuple[str, str]] | None = None,
) -> Path:
    """Create a minimal virtual environment fixture on disk."""
    env_dir.mkdir(parents=True, exist_ok=True)
    if python_version is not None:
        (env_dir / "pyvenv.cfg").write_text(
            f"version = {python_version}\n", encoding="utf-8"
        )
    if packages:
        sp = env_dir / "lib" / "python3.12" / "site-packages"
        sp.mkdir(parents=True, exist_ok=True)
        for index, (name, version) in enumerate(packages):
            dist_info = sp / f"pkg_{index}-{version}.dist-info"
            dist_info.mkdir(parents=True, exist_ok=True)
            (dist_info / "METADATA").write_text(
                f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n\n",
                encoding="utf-8",
            )
    return env_dir


class TestInfoCommand:
    def test_human_output_shows_summary_and_packages_table(
        self, tmp_path: Path
    ) -> None:
        env_dir = _make_venv(
            tmp_path / ".venv",
            python_version="3.12.7",
            packages=[("requests", "2.32.3"), ("click", "8.1.8")],
        )
        result = CliRunner().invoke(cli, ["info", str(env_dir)])

        assert result.exit_code == 0
        assert "Environment Info" in result.output
        assert "3.12.7" in result.output
        assert "Installed packages (2)" in result.output
        assert "click" in result.output
        assert "8.1.8" in result.output
        assert "requests" in result.output
        assert "2.32.3" in result.output
        assert result.output.index("click") < result.output.index("requests")

    def test_human_output_unknown_python_and_no_packages(self, tmp_path: Path) -> None:
        env_dir = _make_venv(tmp_path / "empty-env", python_version=None, packages=[])
        result = CliRunner().invoke(cli, ["info", str(env_dir)])

        assert result.exit_code == 0
        assert "unknown" in result.output
        assert "No installed packages found." in result.output

    def test_human_output_escapes_rich_markup_brackets(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        rel_env = Path("proj [v2]") / "[bold]env"
        _make_venv(
            tmp_path / rel_env,
            python_version="3.12.7",
            packages=[("pkg[extra]", "1.0.0"), ("bad[/b]", "2.0.0")],
        )
        result = CliRunner().invoke(cli, ["info", str(rel_env)], catch_exceptions=False)

        assert result.exit_code == 0
        assert "[v2]" in result.output
        assert "[bold]env" in result.output
        assert "pkg[extra]" in result.output
        assert "bad[/b]" in result.output

    def test_json_output_full_schema_and_order(self, tmp_path: Path) -> None:
        env_dir = _make_venv(
            tmp_path / ".venv",
            python_version="3.12.7",
            packages=[("requests", "2.32.3"), ("click", "8.1.8")],
        )
        result = CliRunner().invoke(cli, ["info", str(env_dir), "--json"])

        assert result.exit_code == 0
        data = json.loads(result.output)
        assert set(data.keys()) == {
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
        assert data["name"] == ".venv"
        assert data["python_version"] == "3.12.7"
        assert data["package_count"] == len(data["packages"]) == 2
        assert data["packages"] == [
            {"name": "click", "version": "8.1.8"},
            {"name": "requests", "version": "2.32.3"},
        ]

    def test_json_output_empty_env(self, tmp_path: Path) -> None:
        env_dir = _make_venv(tmp_path / "empty", python_version=None, packages=[])
        result = CliRunner().invoke(cli, ["info", str(env_dir), "--json"])

        assert result.exit_code == 0
        data = json.loads(result.output)
        assert data["python_version"] is None
        assert data["package_count"] == 0
        assert data["packages"] == []

    def test_nonexistent_path_exits_with_usage_error(self, tmp_path: Path) -> None:
        result = CliRunner().invoke(cli, ["info", str(tmp_path / "missing")])
        assert result.exit_code == 2

    def test_file_path_exits_with_usage_error(self, tmp_path: Path) -> None:
        regular_file = tmp_path / "not_a_dir.txt"
        regular_file.write_text("hi", encoding="utf-8")
        result = CliRunner().invoke(cli, ["info", str(regular_file)])
        assert result.exit_code == 2

    def test_missing_argument_exits_with_usage_error(self) -> None:
        result = CliRunner().invoke(cli, ["info"])
        assert result.exit_code == 2

    def test_runtime_permission_error_surfaces_clean_click_error(
        self, tmp_path: Path
    ) -> None:
        env_dir = _make_venv(tmp_path / ".venv")
        with patch(
            "killpy.commands.info.inspect_environment",
            side_effect=PermissionError("Permission denied"),
        ):
            result = CliRunner().invoke(cli, ["info", str(env_dir)])

        assert result.exit_code == 1
        assert "Error: Permission denied" in result.output
        assert "Traceback" not in result.output

    def test_help_lists_env_and_json(self) -> None:
        result = CliRunner().invoke(cli, ["info", "--help"])
        assert result.exit_code == 0
        assert "ENV" in result.output
        assert "--json" in result.output
