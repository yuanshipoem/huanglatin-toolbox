"""P0 专注写作、精灵日记与成长卡导出的测试。"""

from __future__ import annotations

from pathlib import Path

from core.sprite import SpriteTracker, sprite_file_for_data_dir


def _tracker(tmp_path: Path) -> SpriteTracker:
    return SpriteTracker(sprite_file_for_data_dir(tmp_path))


def test_focus_lifecycle_pause_resume_finish_and_diary(tmp_path: Path) -> None:
    tracker = _tracker(tmp_path)
    base = 1_800_000_000.0
    start = tracker.start_focus(25, now=base)
    assert start["ok"] is True
    focus = start["snapshot"]["focus"]
    assert focus["active"] is True
    assert focus["remaining_seconds"] == 1500.0

    paused = tracker.pause_focus(now=base + 60)
    assert paused["ok"] is True
    assert paused["snapshot"]["focus"]["paused"] is True
    assert paused["snapshot"]["focus"]["elapsed_seconds"] == 60.0

    resumed = tracker.resume_focus(now=base + 120)
    assert resumed["ok"] is True
    paused_seconds = resumed["snapshot"]["focus"]["remaining_seconds"]
    assert paused_seconds == 1440.0

    finished = tracker.finish_focus(now=base + 120 + 1440)
    assert finished["ok"] is True
    assert finished["completed"] is True
    assert finished["minutes"] == 25
    snapshot = finished["snapshot"]
    assert snapshot["focus"]["active"] is False
    assert snapshot["focus"]["today_minutes"] == 25
    assert snapshot["focus"]["today_completed"] == 1
    assert snapshot["focus"]["today_fruit"] == 1
    assert snapshot["focus"]["last_session"]["completed"] is True

    diary = tracker.snapshot(now=base + 120 + 1440)
    today = diary["diary"]["today"]
    assert today["focus_minutes"] == 25
    assert "专注" in today["body"]


def test_focus_due_auto_settles_and_rejects_invalid_duration(tmp_path: Path) -> None:
    tracker = _tracker(tmp_path)
    base = 1_800_000_000.0
    assert tracker.start_focus(30, now=base)["ok"] is False
    tracker.start_focus(45, now=base)
    assert tracker.finish_due_focus(now=base + 100) is None
    due = tracker.finish_due_focus(now=base + 45 * 60 + 1)
    assert due is not None
    assert due["completed"] is True
    assert due["minutes"] == 45


def test_diary_snapshot_and_weekly_letters(tmp_path: Path) -> None:
    tracker = _tracker(tmp_path)
    base = 1_800_000_000.0
    snap = tracker.snapshot(now=base)
    diary = snap["diary"]
    assert diary["today"]["kind"] == "day"
    assert diary["today"]["date"]
    assert diary["entries"]
    assert diary["letters"]
    assert diary["letters"][0]["kind"] == "week"


def test_sprite_panel_focus_diary_and_export_callbacks(qapp, tmp_path: Path) -> None:
    from ui.sprite_panel import SpritePanel

    tracker = _tracker(tmp_path)
    base = 1_800_000_000.0
    events: list[tuple[str, int | None]] = []
    exports: list[tuple[str, object]] = []
    snapshot = tracker.snapshot(now=base)
    panel = SpritePanel(
        snapshot,
        name="阿团",
        on_focus=lambda action, minutes=None: events.append((action, minutes)),
        on_export_card=lambda kind, payload=None: exports.append((kind, payload)),
    )
    tabs = [panel.tabs.tabText(index) for index in range(panel.tabs.count())]
    assert tabs == ["成长", "专注", "日记", "纪念册", "成就"]
    assert not panel.focus_idle_row.isHidden()
    assert panel.focus_active_row.isHidden()
    panel.focus_buttons[25].click()
    assert events == [("start", 25)]
    panel.export_button.click()
    assert exports[-1][0] == "growth"
    assert panel.diary_body.text()
    assert "黄鼹鼠" not in panel.diary_body.text()
    assert panel.letter_body.text()
    assert "黄鼹鼠" not in panel.letter_body.text()
    panel.diary_export_button.click()
    assert exports[-1][0] == "postcard"
    panel.medal_gallery.export_button.click()
    assert exports[-1] == ("medals", None)

    started = tracker.start_focus(25, now=base)
    panel.update_snapshot(started["snapshot"], "阿团")
    assert not panel.focus_active_row.isHidden()
    assert panel.focus_idle_row.isHidden()
    panel._focus_toggle()
    assert events[-1] == ("pause", None)
    panel.close()


def test_growth_card_and_postcard_render_to_png(qapp, tmp_path: Path) -> None:
    from ui.sprite_card import growth_card_image, postcard_image, save_image

    tracker = _tracker(tmp_path)
    base = 1_800_000_000.0
    snapshot = tracker.snapshot(now=base)
    card = growth_card_image(snapshot, "阿团")
    assert not card.isNull()
    assert card.width() == 720
    postcard = postcard_image(snapshot["diary"]["today"], "阿团")
    assert not postcard.isNull()
    assert postcard.width() == 640
    target = tmp_path / "card.png"
    assert save_image(postcard, target) is True
    assert target.exists() and target.stat().st_size > 0


def test_enlarged_sprite_fills_every_pixel_cell_even_with_antialiasing(qapp) -> None:
    """立绘放大后不能把 20×20 网格画成中间漏缝的碎像素。"""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QPainter

    from ui import sprite_art

    unit = 5
    image = QImage(unit * 20, unit * 20, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    # 成长卡和圆角画布会开启平滑；像素本体仍必须笔直、填满自己的色块。
    painter.setRenderHint(QPainter.Antialiasing, True)
    canvas = sprite_art._build_canvas(3, False, sway=0, wave=0)
    sprite_art._render_canvas(painter, 0.0, 0.0, float(unit), canvas)
    assert painter.testRenderHint(QPainter.Antialiasing) is True
    painter.end()

    filled = 0
    for cy, row in enumerate(canvas.cells):
        for cx, char in enumerate(row):
            pixels = {
                image.pixelColor(x, y).alpha()
                for y in range(cy * unit, (cy + 1) * unit)
                for x in range(cx * unit, (cx + 1) * unit)
            }
            if char == ".":
                assert pixels == {0}, (cx, cy)
            else:
                assert pixels == {255}, (cx, cy)
                filled += 1
    assert filled > 120
