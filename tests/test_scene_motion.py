from __future__ import annotations

import time
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QWidget

from core.models import Catalog, Category, Tool
from core.scenes import SceneAction, SceneStore
from ui import scene_motion
from ui.scene_motion import RunProgressBar, SceneCard, play_reveal
from ui.scenes_page import ScenesPage


ROOT = Path(__file__).resolve().parents[1]


def _wait(qapp, predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if predicate():
            return True
        time.sleep(0.005)
    qapp.processEvents()
    return bool(predicate())


def _catalog(tmp_path: Path) -> Catalog:
    catalog = Catalog(tmp_path / "tools.json", tmp_path / "user_tools.json", tmp_path / "state.json")
    catalog.categories = [
        Category(
            id="writing",
            name="写作排版",
            tools=[
                Tool(
                    id="notes",
                    name="文献笔记工坊",
                    description="整理笔记",
                    path=str(ROOT / "README.md"),
                    category_id="writing",
                )
            ],
        )
    ]
    return catalog


def test_reveal_is_one_shot_and_hidden_widget_settles(qapp, monkeypatch):
    card = SceneCard()
    card.setMinimumHeight(64)
    card.resize(240, 64)
    card.show()
    qapp.processEvents()

    monkeypatch.setattr(scene_motion, "motion_enabled", lambda widget=None: False)
    assert play_reveal(card, duration_ms=40) is None
    assert card.graphicsEffect() is None
    assert card.minimumHeight() == 64

    monkeypatch.setattr(scene_motion, "motion_enabled", lambda widget=None: True)
    animation = play_reveal(card, duration_ms=90, travel_px=8)
    assert animation is not None and card.graphicsEffect() is not None
    assert _wait(qapp, lambda: getattr(card, "_scene_reveal", None) is None)
    assert card.graphicsEffect() is None
    assert card.minimumHeight() == 64
    assert card.maximumHeight() == 16777215
    assert getattr(card, "_scene_reveal", None) is None

    pending = play_reveal(card, duration_ms=300, delay_ms=60)
    assert pending is not None
    card.hide()
    qapp.processEvents()
    assert getattr(card, "_scene_reveal", None) is None
    assert card.graphicsEffect() is None
    card.show()
    qapp.processEvents()
    assert play_reveal(card, duration_ms=50) is not None
    card.close()
    qapp.processEvents()


def test_scene_card_hover_and_running_paint_without_clock(qapp, monkeypatch):
    monkeypatch.setattr(scene_motion, "motion_enabled", lambda widget=None: True)
    card = SceneCard()
    card.resize(300, 100)
    card.show()
    qapp.processEvents()
    assert card.running is False and card.pulse == 0.0

    qapp.sendEvent(card, QEvent(QEvent.Type.Enter))
    assert _wait(qapp, lambda: card.hover_progress > 0.999)
    qapp.sendEvent(card, QEvent(QEvent.Type.Leave))
    assert _wait(qapp, lambda: card.hover_progress < 0.001)

    card.set_running(True, animated=False)
    assert card.motion_active is True and card.pulse == 0.5
    card.set_pulse(0.9)
    assert card.pulse == 0.9
    image = card.grab().toImage()
    assert not image.isNull() and image.width() == card.width()
    card.set_running(False)
    assert card.running is False and card.pulse == 0.0
    card.close()
    qapp.processEvents()


def test_run_progress_moves_breathes_and_static_when_disabled(qapp, monkeypatch):
    monkeypatch.setattr(scene_motion, "motion_enabled", lambda widget=None: True)
    bar = RunProgressBar(QColor("#3478F6"), 0.8, start=0.0, running=True, animate=True)
    bar.resize(280, 6)
    bar.show()
    qapp.processEvents()
    assert bar.is_running and bar.is_animating
    assert bar.ratio < 0.8
    bar.set_phase(0.35)
    assert bar.pulse_phase == pytest.approx(0.35)
    assert not bar.grab().toImage().isNull()
    assert _wait(qapp, lambda: not bar.is_animating)
    assert bar.ratio == pytest.approx(0.8)
    assert bar.value() == 800
    assert bar.accessibleName() == "场景执行进度"
    assert "80%" in bar.accessibleDescription()

    bar2 = RunProgressBar(QColor("#6FD0A3"), 1.0, start=0.2, running=False, animate=True)
    bar2.resize(280, 6)
    bar2.show()
    assert bar2.is_animating
    bar2.hide()
    qapp.processEvents()
    assert not bar2.is_animating and bar2.ratio == pytest.approx(1.0)

    monkeypatch.setattr(scene_motion, "motion_enabled", lambda widget=None: False)
    static = RunProgressBar(QColor("#D44949"), 0.5, start=0.0, running=True, animate=True)
    assert not static.is_animating and static.ratio == pytest.approx(0.5)
    static.close()
    bar.close()
    bar2.close()
    qapp.processEvents()


def test_scenes_page_pulse_driver_lives_only_while_running_visible(
    qapp, tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(scene_motion, "motion_enabled", lambda widget=None: True)
    monkeypatch.setattr("ui.scenes_page.motion_enabled", lambda widget=None: True)
    store = SceneStore(tmp_path / "scenes.json")
    scene = store.add_scene(
        "晨间写作",
        "准备好桌面再开工",
        [
            SceneAction(kind="launch_tool", tool_id="notes", tool_name="文献笔记工坊"),
            SceneAction(kind="notify", text="喝口水", delay_seconds=2),
        ],
    )
    page = ScenesPage(store, _catalog(tmp_path))
    page.resize(780, 980)
    page.show()
    qapp.processEvents()
    assert page._pulse_driver.is_active is False
    assert _wait(
        qapp,
        lambda: all(getattr(widget, "_scene_reveal", None) is None for widget in page._scene_cards),
    )

    report = {
        "scene_id": scene.id,
        "scene_name": scene.name,
        "origin": "手动执行",
        "started_clock": "10:00:00",
        "finished_clock": "",
        "elapsed_ms": 0,
        "ok": False,
        "total": 2,
        "succeeded": 0,
        "failed": 0,
        "remaining": 2,
        "cancelled": False,
        "items": [],
    }
    page.on_run_started(report)
    qapp.processEvents()
    running_card = page._scene_cards[0]
    meter = page._progress_meter
    assert running_card.running and meter is not None and meter.is_running
    assert page._pulse_driver.is_active is True
    first_pulse = running_card.pulse
    assert _wait(qapp, lambda: running_card.pulse != first_pulse, timeout=1.0)

    item = {
        "kind": "launch_tool",
        "label": "启动工具",
        "target": "文献笔记工坊",
        "ok": True,
        "message": "已启动",
    }
    report.update(succeeded=1, remaining=1, items=[item])
    page.on_run_step(report, item)
    qapp.processEvents()
    advanced = page._progress_meter
    assert advanced is not None and advanced is not meter
    assert advanced.is_running and advanced.target == pytest.approx(0.5)
    assert len(page._report_rows) == 1
    new_row = page._report_rows[0]
    assert getattr(new_row, "_scene_reveal", None) is not None
    assert _wait(qapp, lambda: not advanced.is_animating)
    assert advanced.ratio == pytest.approx(0.5)
    assert _wait(qapp, lambda: getattr(new_row, "_scene_reveal", None) is None)
    assert new_row.graphicsEffect() is None

    page.hide()
    qapp.processEvents()
    assert page._pulse_driver.is_active is False
    assert getattr(running_card, "_scene_reveal", None) is None
    assert getattr(new_row, "_scene_reveal", None) is None
    assert not advanced.is_animating
    assert page._intro_timer.isActive() is False

    page.show()
    qapp.processEvents()
    assert page._pulse_driver.is_active is True
    assert _wait(
        qapp,
        lambda: all(getattr(widget, "_scene_reveal", None) is None for widget in page._scene_cards),
    )
    # 窗口最小化时，新到的报告直接落位，不在后台另起一段进度动画。
    page.window().showMinimized()
    qapp.processEvents()
    report.update(succeeded=2, remaining=0, finished_clock="10:00:04", elapsed_ms=4000)
    page.on_run_finished(report)
    qapp.processEvents()
    minimized_meter = page._progress_meter
    assert minimized_meter is not None and not minimized_meter.is_running
    assert not minimized_meter.is_animating
    assert minimized_meter.ratio == pytest.approx(1.0)
    page.window().showNormal()
    qapp.processEvents()

    report.update(
        succeeded=1,
        remaining=1,
        finished_clock="",
        elapsed_ms=0,
        items=[item],
    )
    page.on_run_started(report)
    qapp.processEvents()
    report.update(
        ok=True,
        succeeded=2,
        remaining=0,
        finished_clock="10:00:03",
        elapsed_ms=3000,
        items=[
            item,
            {
                "kind": "notify",
                "label": "桌面提醒",
                "target": "喝口水",
                "ok": True,
                "message": "已提醒",
            },
        ],
    )
    page.on_run_finished(report)
    qapp.processEvents()
    assert all(not card.running for card in page._scene_cards)
    assert page._pulse_driver.is_active is False
    final_meter = page._progress_meter
    assert final_meter is not None and not final_meter.is_running
    assert _wait(qapp, lambda: not final_meter.is_animating)
    assert final_meter.ratio == pytest.approx(1.0) and final_meter.value() == 1000

    cancelled = {
        **report,
        "origin": "手动执行",
        "cancelled": True,
        "ok": False,
        "total": 3,
        "succeeded": 1,
        "failed": 0,
        "remaining": 1,
        "items": [item],
        "started_clock": "11:00:00",
    }
    page.on_run_started(cancelled)
    page.on_run_finished(cancelled)
    qapp.processEvents()
    stopped_meter = page._progress_meter
    assert stopped_meter is not None and not stopped_meter.is_running
    assert stopped_meter.target == pytest.approx(1 / 3)
    assert stopped_meter.ratio == pytest.approx(1 / 3)
    assert page._pulse_driver.is_active is False
    page.close()
    qapp.processEvents()
