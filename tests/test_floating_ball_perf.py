from __future__ import annotations

from PySide6.QtCore import Qt, qInstallMessageHandler
from PySide6.QtGui import QImage, QPainter

from core.agents.models import AgentState, Provider
from ui import agent_art as art
from ui import floating_ball as fb
from ui.floating_ball import FloatingBall


def test_animation_clock_prefers_even_frame_spacing(qapp):
    ball = FloatingBall("帧间隔")
    assert ball._clock.timerType() == Qt.PreciseTimer


def test_waiting_and_done_robot_layers_are_cached_on_one_tick_clock(qapp, monkeypatch):
    """等待/完成动效不能再跟着整窗刷新逐帧重画机器人。"""
    ball = FloatingBall("缓存测试")
    calls = []
    original = art.draw_robot

    def counted(*args, **kwargs):
        calls.append(args[4])
        return original(*args, **kwargs)

    monkeypatch.setattr(art, "draw_robot", counted)
    for state, session_id in (
        (AgentState.WAITING, "waiting-session"),
        (AgentState.DONE, "done-session"),
    ):
        first = ball._robot_pixmap(
            Provider.HARNESS, state, 6, 120.0, 1200.0, 1.3, "classic", session_id=session_id
        )
        # 同一 1/12 秒栅格内虽然墙钟在走，也应该复用同一张成图。
        same = ball._robot_pixmap(
            Provider.HARNESS,
            state,
            6,
            120.01,
            1200.01,
            1.3,
            "classic",
            session_id=session_id,
        )
        assert same is first
        # 跨到下一帧才需要重画；两者共用同一栅格，不会各走各的而失效到 24fps。
        next_frame = ball._robot_pixmap(
            Provider.HARNESS,
            state,
            6,
            120.0 + 1 / art.ROBOT_FPS,
            1200.0 + 1 / art.ROBOT_FPS,
            1.3,
            "classic",
            session_id=session_id,
        )
        assert next_frame is not first
    assert len(calls) == 4
    assert len(ball._robot_cache) == 2

    # 换会话必须各自持帧，不能拿上一个会话的造型/状态图像顶替。
    other = ball._robot_pixmap(
        Provider.HARNESS, AgentState.WAITING, 6, 120.0, 1200.0, 1.3, "classic", session_id="other"
    )
    assert other is not first
    assert len(calls) == 5


def test_robot_cache_keeps_fixed_number_of_recent_slots(qapp, monkeypatch):
    ball = FloatingBall("缓存上限")
    monkeypatch.setattr(art, "draw_robot", lambda *args, **kwargs: None)
    for index in range(40):
        ball._robot_pixmap(
            Provider.HARNESS,
            AgentState.IDLE,
            4,
            1.0,
            1200.0,
            float(index),
            "classic",
            session_id=f"idle-{index}",
        )
    assert len(ball._robot_cache) == 32
    # 展示上限是 8 个，但换尺寸/换肤期间可能有旧槽；至少当前 8 个都还留着。
    for index in range(32, 40):
        assert f"idle-{index}" in ball._robot_cache


def test_orb_soft_glow_alpha_stays_in_range_without_qt_warnings(qapp):
    """错误解包曾让 alpha 达到 1.5～3.0，Qt 会拒绝变色并反复刷 invalid value。"""
    previous = fb.Theme.dark
    warnings = []
    old_handler = qInstallMessageHandler(lambda mode, ctx, message: warnings.append(message))
    try:
        for dark in (False, True):
            fb.Theme.dark = dark
            ball = FloatingBall("辉光测试")
            ball._scale = 1.35
            canvas = QImage(max(1, ball.width()), max(1, ball.height()), QImage.Format_ARGB32_Premultiplied)
            canvas.fill(Qt.transparent)
            painter = QPainter(canvas)
            ball._paint_orb(painter)
            painter.end()
            assert canvas.pixelColor(canvas.width() // 2, canvas.height() // 2).alpha() > 0
    finally:
        qInstallMessageHandler(old_handler)
        fb.Theme.dark = previous
    assert not [message for message in warnings if "setAlphaF" in message]


def test_orb_base_layer_is_repainted_only_when_its_inputs_change(qapp, monkeypatch):
    previous = fb.Theme.dark
    try:
        fb.Theme.dark = False
        ball = FloatingBall("怀表缓存")
        calls = {"shadow": 0, "case": 0}
        original_shadow = FloatingBall._paint_shadow
        original_case = FloatingBall._paint_watch_case

        def draw_shadow(self, *args, **kwargs):
            calls["shadow"] += 1
            return original_shadow(self, *args, **kwargs)

        def draw_case(self, *args, **kwargs):
            calls["case"] += 1
            return original_case(self, *args, **kwargs)

        monkeypatch.setattr(FloatingBall, "_paint_shadow", draw_shadow)
        monkeypatch.setattr(FloatingBall, "_paint_watch_case", draw_case)

        def render():
            image = QImage(max(1, ball.width()), max(1, ball.height()), QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            painter = QPainter(image)
            ball._paint_orb(painter)
            painter.end()
            return image

        render()
        base_before = ball._orb_base_cache
        assert base_before is not None
        render()
        assert ball._orb_base_cache is base_before
        assert calls == {"shadow": 1, "case": 1}

        fb.Theme.dark = True
        render()
        assert calls == {"shadow": 2, "case": 2}

        # 悬停会改变投影位置/表壳半径，缓存必须识别并重画。
        ball._hover = 1.0
        render()
        assert calls == {"shadow": 3, "case": 3}
    finally:
        fb.Theme.dark = previous
