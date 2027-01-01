"""Tests for the shared bounded-subprocess helper.

Conventions §20 normally mocks every subprocess, but the timeout behaviour of
``subprocess.run`` cannot be exercised with a mock: the Windows hang only
happens when a real descendant keeps the inherited output handles open.  These
tests therefore spawn real Python processes (explicit exception to §20).
"""

from __future__ import annotations

import locale
import logging
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from killpy.subprocess_utils import run_with_timeout

#: A process that proves it is alive by appending to the file given as argv[1].
_HEARTBEAT = (
    "import sys, time\n"
    "while True:\n"
    "    with open(sys.argv[1], 'a') as fh:\n"
    "        fh.write('x')\n"
    "    time.sleep(0.02)\n"
)


def _wait_until(condition: Callable[[], bool], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition was never met"
        time.sleep(0.02)


def _is_still_beating(heartbeat: Path) -> bool:
    size = heartbeat.stat().st_size
    time.sleep(0.3)
    return heartbeat.stat().st_size != size


def test_captures_output_and_exit_code() -> None:
    result = run_with_timeout(
        [sys.executable, "-c", "print('hello')"],
        timeout=10,
        check=True,
    )

    assert result.returncode == 0
    assert result.stdout.strip() == "hello"


def test_check_raises_called_process_error() -> None:
    with pytest.raises(subprocess.CalledProcessError) as exc_info:
        run_with_timeout(
            [sys.executable, "-c", "import sys; sys.exit(3)"],
            timeout=10,
            check=True,
        )

    assert exc_info.value.returncode == 3


def test_missing_executable_raises_file_not_found() -> None:
    # Every caller treats FileNotFoundError as "the tool is not installed".
    with pytest.raises(FileNotFoundError):
        run_with_timeout(["killpy-no-such-tool"], timeout=10)


def test_output_is_decoded_like_text_mode() -> None:
    encoding = locale.getpreferredencoding(False)
    child = (
        "import sys;"
        f"sys.stdout.buffer.write('first\\r\\nsecond\\r\\n'.encode({encoding!r}));"
        "sys.stdout.buffer.write(b'odd \\xff byte\\n')"
    )

    result = run_with_timeout([sys.executable, "-c", child], timeout=10)

    # Universal newlines, and an undecodable byte does not raise.
    assert result.stdout.splitlines()[:2] == ["first", "second"]
    assert "\r" not in result.stdout
    assert result.stdout.splitlines()[2].startswith("odd ")


def test_timeout_returns_on_time_and_kills_the_grandchild(tmp_path: Path) -> None:
    # The grandchild inherits the parent's stdout/stderr and outlives the
    # process we launched.  With pipes (subprocess.run) the timeout would
    # block until the grandchild exits; this call must return at the bound,
    # and must not leave the grandchild running.
    heartbeat = tmp_path / "grandchild-heartbeat"
    child = (
        "import subprocess, sys, time;"
        f"subprocess.Popen([sys.executable, '-c', {_HEARTBEAT!r}, {str(heartbeat)!r}],"
        " stdout=sys.stdout, stderr=sys.stderr);"
        "time.sleep(60)"
    )

    start = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        run_with_timeout([sys.executable, "-c", child], timeout=2)
    elapsed = time.monotonic() - start

    assert elapsed < 5
    assert heartbeat.exists(), "the grandchild never started"
    assert not _is_still_beating(heartbeat)


def test_interruption_kills_the_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The tool runs in its own session, so Ctrl+C reaches killpy but not the
    # tool: the helper has to kill it before letting the interrupt through.
    heartbeat = tmp_path / "tool-heartbeat"
    real_wait = subprocess.Popen.wait
    waits = 0

    def interrupted_once(self: Any, timeout: float | None = None) -> int:
        nonlocal waits
        waits += 1
        if waits == 1:
            _wait_until(heartbeat.exists)
            raise KeyboardInterrupt
        return real_wait(self, timeout)

    monkeypatch.setattr(subprocess.Popen, "wait", interrupted_once)

    with pytest.raises(KeyboardInterrupt):
        run_with_timeout([sys.executable, "-c", _HEARTBEAT, str(heartbeat)], timeout=60)

    assert not _is_still_beating(heartbeat)


def test_unusable_temp_dir_is_reported(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def no_temp_dir() -> None:
        raise FileNotFoundError("No usable temporary directory found")

    monkeypatch.setattr("killpy.subprocess_utils.tempfile.TemporaryFile", no_temp_dir)

    # Callers map this to "nothing to report", so it must at least be logged
    # where the user can see it.
    with caplog.at_level(logging.WARNING), pytest.raises(OSError):
        run_with_timeout([sys.executable, "-c", "print('hello')"], timeout=10)

    assert "Cannot capture the output" in caplog.text
