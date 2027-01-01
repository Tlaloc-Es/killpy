"""Bounded subprocess execution for read-only enumeration calls.

``subprocess.run(..., timeout=...)`` only kills the process it launched.  On
Windows its follow-up ``communicate()`` then waits for the output pipes to
reach EOF, which never happens while a surviving descendant still holds the
write end.  The same shape leaks the descendant on POSIX.

This helper closes both holes:

* stdout/stderr go to temporary files instead of pipes, so there are no
  reader threads waiting for EOF and the call returns as soon as the killed
  process is gone;
* the tool runs in its own process group/session and the whole tree is
  terminated (``os.killpg`` on POSIX, ``taskkill /T /F`` on Windows) when the
  timeout expires or the wait is interrupted, for example by Ctrl+C.

The tool name is handed to the operating system unchanged, exactly as
``subprocess.run`` does.  Resolving it with ``shutil.which`` first would make
Windows launch ``.bat``/``.cmd`` shims found through ``PATHEXT`` (including
one sitting in the scanned folder), whose arguments ``cmd.exe`` re-parses.
"""

from __future__ import annotations

import locale
import logging
import os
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


def _read_output(handle: IO[bytes]) -> str:
    """Return what the tool wrote to *handle*, decoded as text.

    Same choices as ``subprocess``'s text mode (the locale encoding, or UTF-8
    in Python's UTF-8 mode, and universal newlines), except that undecodable
    bytes are replaced instead of raising: one odd path in a tool's listing
    must not discard the whole listing.
    """
    handle.seek(0)
    text = handle.read().decode(locale.getpreferredencoding(False), errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _capture_file(tool: str) -> IO[bytes]:
    """Open a temporary file to receive one output stream of *tool*."""
    try:
        return tempfile.TemporaryFile()
    except OSError as exc:
        # Callers turn OSError into "nothing to report"; without this line the
        # tool's environments would vanish from the result with no trace.
        logger.warning(
            "Cannot capture the output of %s (no usable temporary file): %s",
            tool,
            exc,
        )
        raise


def _terminate_process_tree(proc: subprocess.Popen[bytes]) -> None:
    """Kill *proc* and every descendant it spawned."""
    if sys.platform == "win32":
        # taskkill walks the tree down from the launched process, so it can
        # only find the descendants while that process is still alive.
        if proc.poll() is None:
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
        # The tool leads its own process group (start_new_session), and the
        # group outlives it for as long as a descendant is running: signal
        # the group even when the tool itself has already exited.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass  # nothing is left in the group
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
    :class:`subprocess.CalledProcessError`, and a missing executable raises
    :class:`FileNotFoundError`.
    """
    args = list(cmd)
    with (
        _capture_file(args[0]) as stdout_file,
        _capture_file(args[0]) as stderr_file,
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
            raise subprocess.TimeoutExpired(
                args,
                timeout,
                output=_read_output(stdout_file),
                stderr=_read_output(stderr_file),
            ) from None
        except BaseException:
            # Ctrl+C or any other interruption.  The tool is in its own
            # session and does not receive the terminal's signal, so it would
            # keep running after killpy is gone.
            _terminate_process_tree(proc)
            raise

        stdout = _read_output(stdout_file)
        stderr = _read_output(stderr_file)

    if check and returncode != 0:
        raise subprocess.CalledProcessError(
            returncode, args, output=stdout, stderr=stderr
        )
    return subprocess.CompletedProcess(args, returncode, stdout, stderr)
