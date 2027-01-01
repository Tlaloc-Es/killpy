"""Scan warnings must surface inside the TUI instead of being written raw.

A detector that cannot answer (conda/pipx timeout, a crash) logs a WARNING on
the ``killpy`` logger. Under Textual that record has to become a notification,
and no handler installed before the app started may write it to the terminal.
"""

from __future__ import annotations

import asyncio
import io
import logging
from pathlib import Path
from unittest.mock import MagicMock

from killpy.cli import _NotifyHandler
from killpy.detectors.base import AbstractDetector
from killpy.scanner import Scanner
from tests.unit.test_cli_multiselect import _make_app

_MESSAGE = "conda env list did not answer within 60s; conda environments are not listed"


def _warning_detector() -> MagicMock:
    def detect(_path: Path) -> list:
        logging.getLogger("killpy.detectors.conda").warning(_MESSAGE)
        return []

    detector = MagicMock(spec=AbstractDetector)
    detector.name = "conda"
    detector.can_handle.return_value = True
    detector.shared_walk = False
    detector.detect.side_effect = detect
    return detector


def test_detector_warning_is_notified_and_not_written_raw(tmp_path: Path) -> None:
    """The WARNING reaches ``App.notify`` and not the pre-existing stderr handler."""

    async def scenario() -> tuple[list[str], str]:
        raw = io.StringIO()
        handler = logging.StreamHandler(raw)  # what basicConfig() installs
        root = logging.getLogger()
        root.addHandler(handler)
        try:
            app, _cleaner = _make_app(tmp_path)
            app.scanner = Scanner(detectors=[_warning_detector()])
            async with app.run_test() as pilot:
                await pilot.pause()
                await app.workers.wait_for_complete()
                await pilot.pause()
                messages = [n.message for n in app._notifications]
            return messages, raw.getvalue()
        finally:
            root.removeHandler(handler)

    messages, raw = asyncio.run(scenario())
    assert any(_MESSAGE in m for m in messages)
    assert raw == ""


def test_brackets_in_a_warning_are_shown_literally(tmp_path: Path) -> None:
    """Paths and error text are not markup: ``proj [v2]`` must stay readable."""
    message = "Path no longer exists: /home/u/proj [v2]/[/b]/.venv"

    async def scenario() -> list[str]:
        app, _cleaner = _make_app(tmp_path)
        async with app.run_test(notifications=True) as pilot:
            await pilot.pause()
            await app.workers.wait_for_complete()
            logging.getLogger("killpy.cleaner").warning(message)
            for _ in range(40):
                await pilot.pause(0.05)
                toasts = list(app.screen.query("Toast"))
                if toasts:
                    return [toast.render().plain for toast in toasts]
            return []

    shown = asyncio.run(scenario())
    assert len(shown) == 1
    assert message in shown[0]


def test_warning_is_not_swallowed_once_the_app_has_exited(tmp_path: Path) -> None:
    """After the TUI stops, ``killpy`` records propagate to the root logger again."""

    async def scenario() -> None:
        app, _cleaner = _make_app(tmp_path)
        async with app.run_test() as pilot:
            await pilot.pause()

    before = list(logging.getLogger("killpy").handlers)
    asyncio.run(scenario())
    assert logging.getLogger("killpy").propagate is True
    assert not [
        h for h in logging.getLogger("killpy").handlers if isinstance(h, _NotifyHandler)
    ]
    assert logging.getLogger("killpy").handlers == before
