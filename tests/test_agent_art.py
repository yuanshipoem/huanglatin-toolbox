from __future__ import annotations

from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QImage, QPainter

from core.agents.models import AgentState, Provider
from ui import agent_art as art


def test_look_for_session_is_stable_and_within_family():
    a = art.look_for_session("session-a", Provider.HARNESS, "classic", rank=2)
    b = art.look_for_session("session-a", Provider.HARNESS, "classic", rank=2)
    assert a == b
    assert a.skin == "classic"
    body, dark, light = art._BODY[Provider.HARNESS]
    # 偏色只是小振幅移动：每个通道与平台基础色相差不超过约 20
    for produced, base in ((a.body, body), (a.dark, dark), (a.light, light)):
        for channel in range(3):
            delta = abs(QColor(produced).red() - QColor(base).red())
            delta = max(delta, abs(QColor(produced).green() - QColor(base).green()))
            delta = max(delta, abs(QColor(produced).blue() - QColor(base).blue()))
            assert delta <= 24


def test_rank_assigns_distinct_accessories():
    variants = [
        art.look_for_session(f"same-platform-{i}", Provider.HARNESS, "classic", rank=i).variant
        for i in range(art.LOOK_VARIANTS)
    ]
    assert variants == list(range(art.LOOK_VARIANTS))
    # 不给 rank 时同一 id 也稳定，并落在有效范围内
    auto = art.look_for_session("auto-session", Provider.WORKBUDDY, "classic")
    assert 0 <= auto.variant < art.LOOK_VARIANTS
    assert auto == art.look_for_session("auto-session", Provider.WORKBUDDY, "classic")


def test_unknown_skin_and_tint_stay_valid():
    look = art.look_for_session("x", Provider.WORKBUDDY, "not-a-skin", rank=5)
    assert look.skin == art.DEFAULT_SKIN
    for value in (look.body, look.dark, look.light):
        assert QColor(value).isValid()


def test_rendered_robots_visibly_differ(qapp):
    def render(look: art.RobotLook) -> QImage:
        image = QImage(240, 240, QImage.Format_ARGB32)
        image.fill(QColor("#F4F1EA"))
        painter = QPainter(image)
        art.draw_robot(
            painter,
            QPointF(40, 60),
            10,
            Provider.HARNESS,
            AgentState.WORKING,
            0.8,
            1.2,
            0.3,
            "classic",
            look=look,
        )
        painter.end()
        return image

    first = art.look_for_session("a", Provider.HARNESS, "classic", rank=0)
    second = art.look_for_session("b", Provider.HARNESS, "classic", rank=1)
    assert render(first) != render(second)


def _render_state(provider, skin, state, t_state):
    image = QImage(200, 200, QImage.Format_ARGB32)
    image.fill(QColor("#F4F1EA"))
    painter = QPainter(image)
    look = art.look_for_session(f"test:{skin}:{state.value}", provider, skin, rank=1)
    art.draw_robot(
        painter, QPointF(20, 30), 8, provider, state, t_state, 0.7, 0.3, skin, look=look
    )
    painter.end()
    return image


def test_animation_advances_and_states_render(qapp):
    # 同一状态不同帧必须产生不同画面（12fps 动画确实在动）
    assert _render_state(Provider.WORKBUDDY, "classic", AgentState.WORKING, 0.0) != _render_state(
        Provider.WORKBUDDY, "classic", AgentState.WORKING, 0.25
    )
    # 所有皮肤 × 状态 × 带 look 的路径都能画，不抛异常（包括 WAITING 的 Harness）
    skins = ["classic", "round", "cat", "cyclops", "tv", "miffy"]
    for skin in skins:
        for provider in (Provider.WORKBUDDY, Provider.HARNESS):
            for state in AgentState:
                _render_state(provider, skin, state, 0.45)
