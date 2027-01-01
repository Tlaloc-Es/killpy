"""Tests for the shared bounded-subprocess helper.

Conventions §20 normally mocks every subprocess, but the timeout behaviour of
``subprocess.run`` cannot be exercised with a mock: the Windows hang only
happens when a real descendant keeps the inherited output handles open.  These
tests therefore spawn real Python processes (explicit exception to §20).
"""

from __future__ import annotations

import subprocess
import sys
import time

import pytest

from killpy.subprocess_utils import run_with_timeout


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


def test_timeout_returns_on_time_when_grandchild_holds_output_open() -> None:
    # The grandchild inherits the parent's stdout/stderr and outlives the
    # process we launched.  With pipes (subprocess.run) the timeout would
    # block until the grandchild exits; this call must return at the bound.
    grandchild = "import time; time.sleep(8)"
    child = (
        "import subprocess, sys, time;"
        f"subprocess.Popen([sys.executable, '-c', {grandchild!r}],"
        " stdout=sys.stdout, stderr=sys.stderr);"
        "time.sleep(60)"
    )

    start = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        run_with_timeout([sys.executable, "-c", child], timeout=2)
    elapsed = time.monotonic() - start

    assert elapsed < 5
