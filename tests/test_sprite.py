"""屏幕小精灵成长账本的测试：基线、增量、活跃时长与重置。"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from core.sprite import (
    LEGACY_WORD_SUFFIXES,
    STAGES,
    SpriteTracker,
    count_effective_words,
    read_document_words,
    reset_progress_file,
    sprite_file_for_data_dir,
    stage_for_xp,
)


def _write_docx(path: Path, text: str) -> None:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml)


def _write_odt(path: Path, text: str) -> None:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">'
        f"<office:body><office:text><text:p>{text}</text:p></office:text></office:body>"
        "</office:document-content>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("content.xml", xml)


def test_count_effective_words_mixes_cjk_and_latin() -> None:
    assert count_effective_words("你好，世界 world 123！") == 6
    assert count_effective_words("   ") == 0


def test_read_document_words_supports_docx_odt_txt_and_legacy_is_unsupported(tmp_path: Path) -> None:
    docx = tmp_path / "a.docx"
    _write_docx(docx, "你好 world")
    odt = tmp_path / "b.odt"
    _write_odt(odt, "你好 世界")
    txt = tmp_path / "c.txt"
    txt.write_text("汉字 123", encoding="utf-8")
    legacy = tmp_path / "old.doc"
    legacy.write_bytes(b"legacy binary")

    assert read_document_words(docx) == 3
    assert read_document_words(odt) == 4
    assert read_document_words(txt) == 3
    assert all(legacy.suffix in LEGACY_WORD_SUFFIXES for legacy in [tmp_path / "x.doc"])
    assert read_document_words(legacy) is None


def test_tracker_first_scan_is_baseline_and_later_words_are_gain(tmp_path: Path) -> None:
    docx = tmp_path / "note.docx"
    _write_docx(docx, "你好 world")
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    tools = [{"id": "t1", "name": "论文", "path": str(docx)}]

    first = tracker.scan(tools, now=1_700_000_000.0)
    assert first["docs_words"] == 3
    assert first["total_xp"] == 0
    assert first["today_words"] == 0

    _write_docx(docx, "你好 world 继续写")
    second = tracker.scan(tools, now=1_700_000_010.0)
    assert second["docs_words"] == 6
    assert second["total_xp"] == 3
    assert second["today_words"] == 3

    # 删减不会倒扣，也不会在回写原始长度时重复加分。
    _write_docx(docx, "你好")
    third = tracker.scan(tools, now=1_700_000_020.0)
    assert third["docs_words"] == 6
    assert third["total_xp"] == 3
    _write_docx(docx, "你好 world 继续写")
    fourth = tracker.scan(tools, now=1_700_000_030.0)
    assert fourth["total_xp"] == 3


def test_tracker_activity_window_adds_daily_minutes(tmp_path: Path) -> None:
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    tools = []
    tracker.scan(tools, now=1_700_000_000.0)
    active = tracker.scan(tools, now=1_700_000_060.0, activity_until=1_700_001_000.0)
    assert active["today_minutes"] == 1
    assert active["time_xp"] == 15
    idle = tracker.scan(tools, now=1_700_000_120.0, activity_until=0.0)
    assert idle["today_minutes"] == 1


def test_tracker_skips_legacy_word_files_and_keeps_removed_documents_out_of_view(tmp_path: Path) -> None:
    docx = tmp_path / "a.docx"
    _write_docx(docx, "正文")
    legacy = tmp_path / "old.doc"
    legacy.write_bytes(b"x")
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    tools = [
        {"id": "t1", "name": "正文", "path": str(docx)},
        {"id": "t2", "name": "旧稿", "path": str(legacy)},
    ]
    snap = tracker.scan(tools, now=1_700_000_000.0)
    assert snap["files"] == 1
    assert snap["skipped"]["unsupported"] == 1

    # 移除工具后，成长账本仍保留，但界面快照不再列出它。
    tracker.scan([], now=1_700_000_010.0)
    snapshot = tracker.snapshot(now=1_700_000_011.0)
    assert snapshot["files"] == 0
    assert snapshot["documents"] == []

    data = json.loads(sprite_file_for_data_dir(tmp_path).read_text(encoding="utf-8"))
    assert data["total_xp"] == 0
    assert len(data["files"]) == 1


def test_reset_progress_baselines_existing_words_again(tmp_path: Path) -> None:
    docx = tmp_path / "a.docx"
    _write_docx(docx, "你好 world")
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    tools = [{"id": "t1", "name": "a", "path": str(docx)}]
    tracker.scan(tools, now=1_700_000_000.0)
    _write_docx(docx, "你好 world 新增")
    grown = tracker.scan(tools, now=1_700_000_010.0)
    assert grown["total_xp"] == 2

    reset_progress_file(sprite_file_for_data_dir(tmp_path))
    fresh = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    after = fresh.scan(tools, now=1_700_000_020.0)
    assert after["total_xp"] == 0
    assert after["docs_words"] == 5


def test_writing_report_aggregates_periods_daily_bars_and_top_docs(tmp_path: Path) -> None:
    from datetime import datetime

    day1 = datetime(2026, 3, 10, 12, 0).timestamp()
    day2 = datetime(2026, 3, 11, 12, 0).timestamp()
    day20 = datetime(2026, 3, 29, 12, 0).timestamp()
    docx = tmp_path / "note.docx"
    _write_docx(docx, "甲" * 3)
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    tools = [{"id": "t1", "name": "论文", "path": str(docx)}]

    tracker.scan(tools, now=day1)  # 基线 3 字
    _write_docx(docx, "甲" * 6)
    tracker.scan(tools, now=day1 + 10)  # 第一天新增 3 字

    tracker.scan(tools, now=day2)  # 把第一天记进 history
    _write_docx(docx, "甲" * 8)
    tracker.scan(tools, now=day2 + 10)  # 第二天新增 2 字

    tracker.scan(tools, now=day20)  # 把第二天记进 history
    _write_docx(docx, "甲" * 10)
    tracker.scan(tools, now=day20 + 10)  # 第二十天新增 2 字

    week = tracker.writing_report("week", days_for_chart=14, now=day20 + 20)
    assert week["period_words"] == 2
    assert week["today_words"] == 2
    assert week["documents"] == 1
    assert week["docs_words"] == 10
    assert week["top"] == [("论文", 10, 7)]
    assert len(week["daily"]) == 14
    assert week["daily"][-1][1] == 2
    assert all(words == 0 for _day, words in week["daily"][:-1])

    month = tracker.writing_report("month", days_for_chart=14, now=day20 + 20)
    assert month["period_words"] == 7

    every = tracker.writing_report("all", days_for_chart=14, now=day20 + 20)
    assert every["period_words"] == 7


def test_sprite_stage_names_follow_evolution_line() -> None:
    assert [stage["name"] for stage in STAGES] == [
        "数码蛋",
        "幼年期",
        "成长期",
        "成熟期",
        "完全体",
        "究极体",
    ]
    assert stage_for_xp(0)["stage_name"] == "数码蛋"
    assert stage_for_xp(800)["stage_name"] == "幼年期"
    assert stage_for_xp(80000)["stage_name"] == "究极体"
    assert stage_for_xp(80000)["is_max"] is True


def test_activity_page_shows_word_writing_stats(qapp, tmp_path: Path) -> None:
    import time

    from core.models import Catalog
    from core.storage import atomic_write_json
    from ui.activity_page import ActivityPage

    default = tmp_path / "tools.json"
    atomic_write_json(default, {"version": 1, "categories": []})
    catalog = Catalog(default, tmp_path / "user_tools.json", tmp_path / "state.json")
    docx = tmp_path / "note.docx"
    _write_docx(docx, "你好 world")
    tracker = SpriteTracker(sprite_file_for_data_dir(tmp_path))
    tracker.scan([{"id": "t1", "name": "论文", "path": str(docx)}], now=time.time())

    page = ActivityPage(catalog)
    assert page.word_metrics.values == ("+0", "0 分钟", "1")
    assert page.word_rows[0].name == "论文"
    assert page.word_rows[0].words == 3
    assert page.word_docs_empty.isHidden()
    page.close()


def test_sprite_panel_renames_sprite(qapp) -> None:
    from ui.sprite_panel import SpritePanel

    names: list[str] = []
    panel = SpritePanel(
        {"stage": stage_for_xp(0), "files": 0, "docs_words": 0},
        name="小墨",
        on_rename=names.append,
    )
    panel.name_edit.setText("阿团")
    panel._apply_name()
    assert names == ["阿团"]
    assert panel.name_edit.text() == "阿团"
    assert "阿团" in panel.title_label.text()
    panel.close()


def test_sprite_art_draws_six_distinct_stages_with_margins() -> None:
    from ui.sprite_art import _GRID, _build_canvas

    boards: list[tuple[tuple[str, ...], ...]] = []
    for level in range(1, 7):
        canvas = _build_canvas(level, False)
        assert len(canvas.cells) == _GRID
        assert all(len(row) == _GRID for row in canvas.cells)
        assert all(ch == "." for ch in canvas.cells[0])
        assert all(ch == "." for ch in canvas.cells[-1])
        assert all(row[0] == "." and row[-1] == "." for row in canvas.cells)
        assert any(ch != "." for row in canvas.cells for ch in row)
        boards.append(tuple(tuple(row) for row in canvas.cells))
    assert len(set(boards)) == 6


def test_sprite_animation_frames_differ_over_time() -> None:
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    from ui.sprite_art import draw_sprite_screen

    snapshot = {
        "name": "黄鼹鼠",
        "docs_words": 1200,
        "today_words": 80,
        "stage": stage_for_xp(12000),
    }

    def frame(now: float, **kwargs) -> bytes:
        image = QImage(260, 220, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        draw_sprite_screen(painter, QRectF(0, 0, 260, 220), snapshot, now, **kwargs)
        painter.end()
        return bytes(image.constBits())

    assert frame(0.0) != frame(0.35)
    # 被点、涨字庆祝和 hover 都应当改变画面，且不抛异常。
    assert frame(1.0) != frame(1.0, poke_at=0.9)
    assert frame(1.0) != frame(1.0, celebrate_at=0.8)
    assert frame(1.0) != frame(1.0, hover=1.0)


def test_sprite_animation_actions_change_canvas() -> None:
    from ui.sprite_art import _build_canvas

    calm = _build_canvas(3, False)
    lively = _build_canvas(3, False, sway=1, wave=1, bounce=-1)
    assert calm.cells != lively.cells
    assert _build_canvas(2, False).cells != _build_canvas(2, False, arm=1).cells
    assert _build_canvas(4, False).cells != _build_canvas(4, False, page=2, glint=1).cells
    assert _build_canvas(5, False).cells != _build_canvas(5, False, flutter=1).cells
    assert _build_canvas(6, False, halo_phase=0).cells != _build_canvas(6, False, halo_phase=2).cells


def test_sprite_ball_celebrates_when_words_grow(qapp) -> None:
    from ui.floating_ball import FloatingBall

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        first = {"docs_words": 10, "total_xp": 0, "stage": stage_for_xp(0)}
        ball.set_sprite_snapshot(first)
        assert ball._sprite_celebrate_at < 0
        grown = {"docs_words": 12, "total_xp": 2, "stage": stage_for_xp(0)}
        ball.set_sprite_snapshot(grown)
        assert ball._sprite_celebrate_at >= 0
    finally:
        ball.close()


def test_sprite_ball_native_click_routes_agree_with_painted_body(qapp) -> None:
    """真实绘制才有命中区：单击一次互动，双击只开面板；屏幕空白仍开工具箱。"""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    from ui.floating_ball import FloatingBall

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        ball._apply_size()
        ball.show()
        ball._enter = 1.0
        ball.grab()
        event_pos = QPointF(ball._sprite_hit.center().toPoint())
        global_pos = QPointF(ball.mapToGlobal(event_pos.toPoint()))
        assert ball._sprite_at(event_pos)
        assert not ball._sprite_at(QPointF(6, 6))
        seen = []
        ball.activated.connect(lambda: seen.append("toolbox"))
        ball._pet_sprite = lambda: seen.append("pet")
        ball.spriteRequested.connect(lambda: seen.append("panel"))

        def mouse(kind):
            event = QMouseEvent(kind, event_pos, global_pos, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
            QApplication.sendEvent(ball, event)

        mouse(QEvent.MouseButtonPress)
        mouse(QEvent.MouseButtonRelease)
        assert ball._sprite_click_timer.isActive()
        assert not seen
        ball._sprite_click_timer.timeout.emit()
        assert seen == ["pet"]

        mouse(QEvent.MouseButtonPress)
        mouse(QEvent.MouseButtonDblClick)
        mouse(QEvent.MouseButtonRelease)
        assert seen == ["pet", "panel"]
        mouse(QEvent.MouseButtonPress)
        mouse(QEvent.MouseButtonRelease)
        ball._sprite_click_timer.timeout.emit()
        assert seen == ["pet", "panel", "pet"]
    finally:
        ball.close()


class _BallMouseEvent:
    """测试用的最小鼠标事件：只提供 FloatingBall handler 用到的接口。"""

    def __init__(self, x: float, y: float, button=None) -> None:
        from PySide6.QtCore import QPointF
        from PySide6.QtCore import Qt

        self._pos = QPointF(x, y)
        self._button = Qt.LeftButton if button is None else button
        self.accepted = False

    def button(self):
        return self._button

    def position(self):
        return self._pos

    def globalPosition(self):
        return self._pos

    def accept(self) -> None:
        self.accepted = True

    def ignore(self) -> None:
        pass


def _sprite_ball_with_hit(qapp):
    from ui.floating_ball import FloatingBall

    ball = FloatingBall("测试")
    ball.set_mini_mode("sprite")
    # 用界面实际绘制出的本体、遮罩和碰撞区，不手填一个假设的矩形。
    ball._apply_size()
    ball.show()
    ball._enter = 1.0
    ball.grab()
    assert not ball._sprite_hit.isEmpty()
    return ball


def _say_click(ball, x: float, y: float) -> _BallMouseEvent:
    from PySide6.QtWidgets import QApplication

    press = _BallMouseEvent(x, y)
    ball.mousePressEvent(press)
    release = _BallMouseEvent(x, y)
    ball.mouseReleaseEvent(release)
    QApplication.processEvents()
    return release


def test_sprite_ball_click_on_sprite_pets_and_blank_opens_toolbox(qapp) -> None:
    from PySide6.QtTest import QTest

    ball = _sprite_ball_with_hit(qapp)
    activated = []
    interacted = []
    requested = []
    ball.activated.connect(lambda: activated.append(True))
    ball.spriteInteracted.connect(interacted.append)
    ball.spriteRequested.connect(lambda: requested.append(True))
    try:
        # 单击本体：先等过双击窗口，应互动而不是打开工具箱/精灵面板
        center = ball._sprite_hit.center()
        _say_click(ball, center.x(), center.y())
        assert interacted == []
        assert ball._sprite_click_timer.isActive() is True
        QTest.qWait(520)
        assert interacted == ["pet"]
        assert activated == []
        assert requested == []

        # 单击屏幕空白（机壳）：立刻唤出工具箱，不触发互动
        _say_click(ball, 6, 6)
        assert activated == [True]
        assert interacted == ["pet"]
        assert requested == []
    finally:
        ball._sprite_click_timer.stop()
        ball.close()


def test_sprite_ball_double_click_on_sprite_opens_panel_without_petting(qapp) -> None:
    from PySide6.QtTest import QTest

    ball = _sprite_ball_with_hit(qapp)
    activated = []
    interacted = []
    requested = []
    ball.activated.connect(lambda: activated.append(True))
    ball.spriteInteracted.connect(interacted.append)
    ball.spriteRequested.connect(lambda: requested.append(True))
    try:
        center = ball._sprite_hit.center()
        _say_click(ball, center.x(), center.y())
        dbl = _BallMouseEvent(center.x(), center.y())
        ball.mouseDoubleClickEvent(dbl)
        assert dbl.accepted is True
        assert requested == [True]
        # 双击后的最后一次 release 不应补一次摸摸头
        ball.mouseReleaseEvent(_BallMouseEvent(center.x(), center.y()))
        QTest.qWait(520)
        assert interacted == []
        assert activated == []
        assert requested == [True]
    finally:
        ball._sprite_click_timer.stop()
        ball.close()


def test_sprite_ball_double_click_on_blank_does_not_open_sprite_panel(qapp) -> None:
    from PySide6.QtTest import QTest

    ball = _sprite_ball_with_hit(qapp)
    requested = []
    activated_count = []
    ball.activated.connect(lambda: activated_count.append(True))
    ball.spriteRequested.connect(lambda: requested.append(True))
    try:
        _say_click(ball, 6, 6)
        dbl = _BallMouseEvent(6, 6)
        ball.mouseDoubleClickEvent(dbl)
        ball.mouseReleaseEvent(_BallMouseEvent(6, 6))
        QTest.qWait(450)
        assert requested == []
        assert len(activated_count) == 1  # 首击唤出工具箱，双击不重复弹面板
    finally:
        ball._sprite_click_timer.stop()
        ball.close()


def test_sprite_ball_actually_paints_the_sprite_in_mini_mode(qapp) -> None:
    """回归：图片曾按自己的 0×0 尺寸缩放，画布非空却永远画不出精灵。"""
    from PySide6.QtWidgets import QApplication
    from ui.floating_ball import FloatingBall
    from ui.sprite_art import _GRID

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        ball._apply_size()
        ball.show()
        ball._enter = 1.0
        QApplication.processEvents()
        rendered = ball.grab().toImage()
        frame = ball._sprite_frame_cache
        sprite = frame["sprite"]
        assert not sprite.isNull()
        assert sprite.width() == sprite.height()
        assert sprite.width() >= _GRID
        # 最终合成图（经过屏幕玻璃与扫描线）的命中区里确实有金色精灵像素。
        ratio = rendered.width() / ball.width()
        hit = ball._sprite_hit
        warm_pixels = 0
        for y in range(max(0, int(hit.top() * ratio)), min(rendered.height(), int(hit.bottom() * ratio) + 1)):
            for x in range(max(0, int(hit.left() * ratio)), min(rendered.width(), int(hit.right() * ratio) + 1)):
                r, g, b, a = rendered.pixelColor(x, y).getRgb()
                if a > 200 and r > 90 and r > g + 12 and g > b + 20:
                    warm_pixels += 1
        assert warm_pixels > 50
    finally:
        ball.close()


def test_sprite_screen_footer_shows_stage_progress() -> None:
    """进度不应只存在于文字提示：底部信息区会随阶段进度真正填色。"""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QImage, QPainter
    from ui.sprite_art import draw_sprite_screen

    def footer_bytes(progress: float) -> bytes:
        stage = dict(stage_for_xp(0), progress=progress)
        snapshot = {"name": "黄鼹鼠", "docs_words": 1200, "today_words": 80, "stage": stage}
        image = QImage(260, 220, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        try:
            draw_sprite_screen(painter, QRectF(0, 0, 260, 220), snapshot, 0.0)
        finally:
            painter.end()
        return bytes(image.copy(0, int(image.height() * 0.80), image.width(), image.height() - int(image.height() * 0.80)).constBits())

    idle = footer_bytes(0.0)
    half = footer_bytes(0.5)
    assert idle != half


def test_sprite_ball_snap_helpers_move_to_target_top_left(qapp, monkeypatch) -> None:
    """回归：吸附目标本来是 QRect，曾误调用 QPoint 才有的 topLeft。"""
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QApplication
    from ui import window_snap
    from ui.floating_ball import FloatingBall

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        ball._apply_size()
        ball.show()
        ball.set_style("crt")
        ball._snap_enabled = True
        moved: list[tuple[int, int]] = []
        ball.movedTo.connect(lambda point: moved.append((point.x(), point.y())))
        target = QRect(120, 90, ball.width(), ball.height())
        host = QRect(200, 100, 300, 300)
        monkeypatch.setattr(window_snap, "find_snap", lambda geometry, threshold: (4242, host, "left"))
        monkeypatch.setattr(window_snap, "snap_position", lambda geometry, rect, side: target)
        ball.move(60, 60)
        QApplication.processEvents()
        assert ball._try_snap() is True
        assert ball.pos() == target.topLeft()
        assert moved == [(target.x(), target.y())]
        follow = QRect(140, 110, ball.width(), ball.height())
        monkeypatch.setattr(window_snap, "rect_of", lambda hwnd: QRect(260, 120, 300, 300))
        monkeypatch.setattr(window_snap, "snap_position", lambda geometry, rect, side: follow)
        ball._follow_snap()
        assert ball.pos() == follow.topLeft()
        assert moved[-1] == (follow.x(), follow.y())
    finally:
        ball._snap_timer.stop()
        ball._release_snap()
        ball.close()


def test_ball_work_area_keeps_widget_inside_secondary_screen() -> None:
    """整窗落在副屏时不能按主屏边界截断；离屏位置则退回最近屏幕。"""
    from PySide6.QtCore import QPoint, QRect
    from ui.floating_ball import _best_work_area, _clamp_rect_to_work_areas

    primary = QRect(0, 0, 1920, 1040)
    left = QRect(-1920, 0, 1920, 1080)
    right = QRect(1920, 0, 2560, 1400)
    areas = [primary, right, left]

    on_right = QRect(right.left() + 420, 300, 300, 280)
    assert _best_work_area(on_right, areas) == right
    assert _clamp_rect_to_work_areas(on_right, areas) == on_right.topLeft()

    on_left = QRect(-1500, 200, 300, 280)
    assert _best_work_area(on_left, areas) == left
    assert _clamp_rect_to_work_areas(on_left, areas) == on_left.topLeft()

    # 显示器拔掉/换布局后，上次坐标可能没有任何交集：夹进最近屏幕。
    too_high = QRect(-1500, -400, 300, 280)
    assert _clamp_rect_to_work_areas(too_high, areas) == QPoint(-1500, 0)


def test_ball_move_to_saved_accepts_secondary_and_recovers_offscreen(qapp, monkeypatch) -> None:
    from PySide6.QtCore import QPoint, QRect
    from ui import floating_ball
    from ui.floating_ball import FloatingBall

    primary = QRect(0, 0, 1920, 1040)
    secondary = QRect(-1920, 0, 1920, 1080)
    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        ball._apply_size()
        monkeypatch.setattr(floating_ball, "_work_areas", lambda: [primary, secondary])
        saved = QPoint(-1400, 520)
        ball.move_to_saved(saved)
        assert ball.pos() == saved

        # 上次在已经断开的屏幕外：按可用屏幕列表收回，而不是继续丢着。
        monkeypatch.setattr(floating_ball, "_work_areas", lambda: [primary])
        ball.move_to_saved(QPoint(5000, 5000))
        assert primary.contains(ball.geometry())
        assert ball.geometry().right() == primary.right()
        assert ball.geometry().bottom() == primary.bottom()
    finally:
        ball._release_snap()
        ball.close()


def test_ball_dragging_suspends_snap_follow_but_click_keeps_it(qapp, monkeypatch) -> None:
    from PySide6.QtCore import QPoint, QPointF, QRect, Qt
    from PySide6.QtWidgets import QApplication
    from ui import floating_ball, window_snap
    from ui.floating_ball import FloatingBall

    class _Mouse:
        def __init__(self, x: float, y: float) -> None:
            self._global = QPointF(x, y)

        def button(self):
            return Qt.LeftButton

        def buttons(self):
            return Qt.LeftButton

        def globalPosition(self) -> QPointF:
            return self._global

        def position(self) -> QPointF:
            return QPointF(40, 40)

    ball = FloatingBall("测试")
    try:
        ball.set_mini_mode("sprite")
        ball._apply_size()
        ball.show()
        ball.set_style("crt")
        ball.move(120, 140)
        ball._apply_size()
        ball._snap_enabled = True
        ball._snapped_hwnd = 4242
        ball._snapped_side = "right"
        ball._snap_timer.start()
        QApplication.processEvents()
        start = ball.pos()
        press_x, press_y = start.x() + 40, start.y() + 40

        # 轻点不拆散吸附关系：按住期间暂停，松手后重新跟随。
        ball.mousePressEvent(_Mouse(press_x, press_y))
        assert not ball._snap_timer.isActive()
        assert ball._snapped_hwnd == 4242
        monkeypatch.setattr(window_snap, "rect_of", lambda hwnd: QRect(500, 500, 600, 400))
        monkeypatch.setattr(window_snap, "snap_position", lambda geometry, rect, side: QRect(10, 10, 300, 280))
        # 定时器回调哪怕已经排在事件队列里，也必须在按住时自动退让。
        ball._follow_snap()
        assert ball.pos() == start
        assert ball._snapped_hwnd == 4242
        ball.mouseReleaseEvent(_Mouse(press_x, press_y))
        assert ball._snap_timer.isActive()
        assert ball._snapped_hwnd == 4242

        # 真拖动：先松开吸附关系，再移动。之后就算旧的跟随定时器再触发，
        # 也不能把球扯回目标窗口——这就是原先「拖动抽搐、过不了屏」的回归。
        ball.mousePressEvent(_Mouse(press_x, press_y))
        ball.mouseMoveEvent(_Mouse(press_x + 90, press_y + 70))
        assert ball._snapped_hwnd is None
        assert not ball._snap_timer.isActive()
        assert ball.pos() == QPoint(start.x() + 90, start.y() + 70)
        moved_pos = ball.pos()
        ball._follow_snap()
        assert ball.pos() == moved_pos
        assert not ball._snap_timer.isActive()
        monkeypatch.setattr(window_snap, "find_snap", lambda geometry, threshold: None)
        monkeypatch.setattr(floating_ball, "_work_areas", lambda: [QRect(0, 0, 1920, 1040)])
        ball.mouseReleaseEvent(_Mouse(press_x + 90, press_y + 70))
        assert ball.pos() == moved_pos
        assert ball._snapped_hwnd is None
    finally:
        ball._release_snap()
        ball.close()
