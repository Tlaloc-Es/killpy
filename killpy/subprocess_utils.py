"""Bounded subprocess execution for read-only enumeration calls.

``subprocess.run(..., timeout=...)`` only kills the process it launched.  On
Windows its follow-up ``communicate()`` then waits for the output pipes to
reach EOF, which never happens while a surviving descendant still holds the
write end.  The same shape leaks the descendant on POSIX.

This helper closes both holes:

* stdout/stderr go to temporary files instead of pipes, so there are no
  reader threads waiting for EOF and the call returns as soon as the killed
  process is gone;
* the tool runs in its own process group/session and a timeout terminates the
  whole tree (``os.killpg`` on POSIX, ``taskkill /T /F`` on Windows).
"""

from __future__ import annotations

import locale
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from typing import IO

logger = logging.getLogger(__name__)

#: How long to wait for a process to disappear after it was killed.
_KILL_WAIT_SECONDS = 5
#: Upper bound for the ``taskkill`` cleanup helper itself.
_TASKKILL_TIMEOUT_SECONDS = 10


def _read_output(handle: IO[bytes]) -> bytes:
    handle.seek(0)
    return handle.read()


def _decode(data: bytes) -> str:
    return data.decode(locale.getencoding(), errors="replace")


def _terminate_process_tree(proc: subprocess.Popen[bytes]) -> None:
    """Kill *proc* and every descendant it spawned."""
    if proc.poll() is not None:
        return

    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                check=False,
                capture_output=True,
                timeout=_TASKKILL_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            logger.debug("taskkill failed for pid %s: %s", proc.pid, exc)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError as exc:
            logger.debug("killpg failed for pid %s: %s", proc.pid, exc)

    try:
        proc.kill()
    except OSError as exc:
        logger.debug("kill failed for pid %s: %s", proc.pid, exc)

    try:
        proc.wait(timeout=_KILL_WAIT_SECONDS)
    except subprocess.TimeoutExpired:
        logger.debug("Process %s did not exit after kill", proc.pid)


def run_with_timeout(
    cmd: Sequence[str],
    *,
    timeout: float,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run *cmd*, capturing text output, and kill its process tree on timeout.

    The interface mirrors the ``subprocess.run`` subset used by the read-only
    enumeration calls: on timeout it raises :class:`subprocess.TimeoutExpired`,
    with ``check=True`` a non-zero exit raises
    :class:`subprocess.CalledProcessError`.
    """
    args = list(cmd)
    # Resolve like ``shutil.which`` so the tool found by ``can_handle()`` is
    # the one launched; on Windows a bare name skips ``PATHEXT`` launchers
    # such as ``condabin\conda.bat``.
    resolved = shutil.which(args[0])
    if resolved is not None:
        args[0] = resolved

    with (
        tempfile.TemporaryFile() as stdout_file,
        tempfile.TemporaryFile() as stderr_file,
    ):
        if sys.platform == "win32":
            proc = subprocess.Popen(
                args,
                stdout=stdout_file,
                stderr=stderr_file,
            )
        else:
            proc = subprocess.Popen(
                args,
                stdout=stdout_file,
                stderr=stderr_file,
                start_new_session=True,
            )
        try:
            returncode = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _terminate_process_tree(proc)
            stdout = _decode(_read_output(stdout_file))
            stderr = _decode(_read_output(stderr_file))
            raise subprocess.TimeoutExpired(
                args, timeout, output=stdout, stderr=stderr
            ) from None

        stdout = _decode(_read_output(stdout_file))
        stderr = _decode(_read_output(stderr_file))

    if check and returncode != 0:
        raise subprocess.CalledProcessError(
            returncode, args, output=stdout, stderr=stderr
        )
    return subprocess.CompletedProcess(args, returncode, stdout, stderr)
