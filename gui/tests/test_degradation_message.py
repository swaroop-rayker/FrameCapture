"""What the user is told when a recording degrades (BUG-063)."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from framecapture_gui.engine import EngineController
from framecapture_gui.ipc.protocol import Event


def _heard(qapp: QApplication, bodies: list[dict[str, int]]) -> list[tuple[str, str]]:
    controller = EngineController(Path("nowhere.exe"))
    heard: list[tuple[str, str]] = []
    controller.notified.connect(lambda severity, text: heard.append((severity, text)))
    for body in bodies:
        controller._on_event(Event.DEGRADATION_CHANGED, dict(body))
    qapp.processEvents()
    return heard


@pytest.mark.parametrize("rung", range(1, 7))
def test_each_step_down_is_said_in_words_and_never_by_number(qapp: QApplication, rung: int) -> None:
    heard = _heard(qapp, [{"rung": rung, "previous": rung - 1}])
    assert [severity for severity, _ in heard] == ["warning"]
    assert "rung" not in heard[0][1] and str(rung) not in heard[0][1]


def test_recovering_or_stopping_is_not_a_warning(qapp: QApplication) -> None:
    assert _heard(qapp, [{"rung": 0, "previous": 3}, {"rung": 2, "previous": 3}]) == []
