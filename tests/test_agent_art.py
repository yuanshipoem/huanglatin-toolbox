from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from core.agents.models import AgentSession, AgentState, Provider
from ui import agent_art as art
from ui.floating_ball import STATE_COLOR, FloatingBall, _AgentCard, _DanmakuItem, _describe_tool


def test_look_for_session_is_stable_and_within_family():
    a = art.look_for_session("session-a", Provider.HARNESS, "classic")
    b = art.look_for_session("session-a", Provider.HARNESS, "classic")
    assert a == b
    assert a.skin in art.ROBOT_SKINS
    body, dark, light = art._BODY[Provider.HARNESS]
    # 偏色只是小振幅移动：每个通道与平台基础色相差不超过约 20
    for produced, base in ((a.body, body), (a.dark, dark), (a.light, light)):
        for channel in range(3):
            delta = abs(QColor(produced).red() - QColor(base).red())
            delta = max(delta, abs(QColor(produced).green() - QColor(base).green()))
            delta = max(delta, abs(QColor(produced).blue() - QColor(base).blue()))
            assert delta <= 24


def test_one_platform_mixes_skins_and_is_stable():
    looks = [
        art.look_for_session(f"same-platform-{i:02d}", Provider.HARNESS, "classic")
        for i in range(24)
    ]
    # 同一平台的多个会话应该混用多种剪影与小配饰，而不是同一个造型只换配饰
    assert len({look.skin for look in looks}) >= 3
    assert len({look.variant for look in looks}) >= 4
    assert all(look.skin in art.ROBOT_SKINS for look in looks)
    # 同一会话每次算出来都一样，也不受其它会话顺序影响
    assert art.look_for_session("same-platform-03", Provider.HARNESS, "classic") == looks[3]
    auto = art.look_for_session("auto-session", Provider.WORKBUDDY, "classic")
    assert 0 <= auto.variant < art.LOOK_VARIANTS
    assert auto == art.look_for_session("auto-session", Provider.WORKBUDDY, "classic")


def test_preferred_skin_is_weighted_in_pool():
    pool = art._session_skin_pool("cat")
    assert pool.count("cat") == 2
    assert set(pool) == set(art.ROBOT_SKINS)


def test_plan_layout_keeps_names_visible_across_supported_scales():
    # 默认 110%：8 个会话用 2×4 全部显示；宁可让精灵小一档，也不拿名字换尺寸
    assert art.plan_layout(8, 112.2, 81.4, 9.9) == (2, 4, 1, 8, True)
    # 140%：2×4 全部 8 个，32px 精灵，带名牌
    assert art.plan_layout(8, 142.8, 103.6, 12.6) == (2, 4, 2, 8, True)
    # 200%：48px 精灵
    assert art.plan_layout(8, 204.0, 148.0, 18.0) == (2, 4, 3, 8, True)
    # 5/6 个在默认尺寸下走 2×3 全部显示，并保留名牌
    assert art.plan_layout(6, 112.2, 81.4, 9.9) == (2, 3, 1, 6, True)
    # 极小 60%：8 个退为 2×2 显示 4 个 + 溢出，但可见的 4 个仍保留名牌
    assert art.plan_layout(8, 61.2, 44.4, art.tape_height(0.6)) == (2, 2, 1, 4, True)
    # 1~8 个会话 × 支持的全部缩放档位，名牌都不能因格子太窄而被藏掉
    for count in range(1, 9):
        for scale in (0.6, 0.8, 1.0, 1.1, 1.4, 2.0):
            width = art.SCREEN.width() * scale
            height = art.SCREEN.height() * scale
            tape_h = art.tape_height(scale)
            rows, cols, unit, visible, show_tape = art.plan_layout(
                count, width, height, tape_h
            )
            assert show_tape is True
            assert visible >= 1
            cell_h = (height - (rows - 1) * art.row_gap(rows, height)) / rows
            assert cell_h >= 16 + tape_h - 3.01


def test_agent_card_lists_up_to_eight_sessions(qapp):
    sessions = [
        AgentSession(id=f"c{i}", title=f"会话{i}", updated=float(i))
        for i in range(10)
    ]
    card = _AgentCard()
    card.set_sessions(sessions, 100.0)
    assert len(card._rows()) == 8
    assert card.height() == card.HEADER + card.FOOTER + 6 + 8 * card.ROW


def test_unknown_skin_and_tint_stay_valid():
    look = art.look_for_session("x", Provider.WORKBUDDY, "not-a-skin")
    assert look.skin in art.ROBOT_SKINS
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

    first = art.look_for_session("a", Provider.HARNESS, "classic")
    second = art.look_for_session("b", Provider.HARNESS, "classic")
    assert render(first) != render(second)


def _render_state(provider, skin, state, t_state):
    image = QImage(200, 200, QImage.Format_ARGB32)
    image.fill(QColor("#F4F1EA"))
    painter = QPainter(image)
    look = art.look_for_session(f"test:{skin}:{state.value}", provider, skin)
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


def test_describe_tool_actions():
    assert _describe_tool("Bash") == "跑命令"
    assert _describe_tool("functions.Grep") == "搜代码"
    assert _describe_tool("web_fetch") == "查资料"
    assert _describe_tool("Write") == "改代码"
    assert _describe_tool("TodoWrite") == "列清单"
    assert _describe_tool("NotebookEdit") == "改笔记"
    assert _describe_tool("") == ""
    assert _describe_tool("my_tool").startswith("调用 ")


def test_danmaku_content_is_contextual_and_expressive(qapp):
    now = 1000.0
    base = AgentSession(
        id="dsh:1",
        provider=Provider.HARNESS,
        title="解帧",
        project="jiezhen-annotator",
        state=AgentState.WORKING,
        detail="Bash",
        since=now - 65,
        updated=now,
    )

    ball = FloatingBall("预览")
    ball._sessions = [base]
    full, color, icon, head, body = ball._next_danmaku(0, now)
    assert icon == "working"
    assert head == "解帧"
    assert "跑命令" in body
    assert color == STATE_COLOR[AgentState.WORKING]
    assert full == f"{head} · {body}"

    ball._sessions = [
        replace(base, state=AgentState.WAITING, detail="", since=now - 20, finished=True)
    ]
    _, _, waiting_icon, waiting_head, waiting_body = ball._next_danmaku(0, now)
    assert waiting_icon == "waiting"
    assert waiting_head == "解帧"
    assert "等" in waiting_body

    multi = FloatingBall("预览")
    multi._sessions = [
        base,
        replace(
            base,
            id="dsh:2",
            title="卷帙",
            state=AgentState.THINKING,
            detail="Grep",
        ),
    ]
    multi._danmaku_seq = 4  # 下一条 seq=5，插入全局简报
    _, _, aggregate_icon, aggregate_head, aggregate_body = multi._next_danmaku(0, now)
    assert aggregate_icon == "broadcast"
    assert aggregate_head == "简报"
    assert "会话" in aggregate_body


def _render_danmaku(icons, t):
    image = QImage(360, 180, QImage.Format_ARGB32)
    image.fill(QColor("#1A1A1A"))
    rows = []
    for index, icon in enumerate(icons):
        rows.append(
            [
                _DanmakuItem(
                    f"会话{index} · 正在跑命令",
                    "#FFB020",
                    offset=250.0,
                    width=130.0,
                    icon=icon,
                    head=f"会话{index}",
                    body="正在跑命令",
                    seed=index * 0.31,
                )
            ]
        )
    painter = QPainter(image)
    art.draw_danmaku(painter, QRectF(0, 0, 360, 180), SimpleNamespace(rows=rows), t)
    painter.end()
    return image


def test_danmaku_draws_every_icon_and_animates(qapp):
    icons = ["working", "thinking", "waiting", "done", "idle", "broadcast", "dot", "offline"]
    first = _render_danmaku(icons, 0.0)
    second = _render_danmaku(icons, 0.8)
    assert first != second
    # 兼容旧的纯文本弹幕（没有 head/body/icon 字段）
    image = QImage(240, 80, QImage.Format_ARGB32)
    image.fill(QColor("#1A1A1A"))
    painter = QPainter(image)
    old = _DanmakuItem("旧式弹幕", "#FFFFFF", offset=120.0, width=80.0)
    art.draw_danmaku(painter, QRectF(0, 0, 240, 80), SimpleNamespace(rows=[[old]]), 0.2)
    painter.end()
