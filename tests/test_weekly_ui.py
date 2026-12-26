from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel

from core.weekly import MAX_RESPONSE_CHARS, WeeklyReportStore
import ui.weekly_page as weekly_ui
from ui.weekly_page import WeeklyPage


def ts(year: int, month: int, day: int, hour: int = 8) -> float:
    return datetime(year, month, day, hour).timestamp()


def day(words: int = 0, seconds: int = 0, launches: int = 0) -> dict:
    return {
        "tools": {
            "wps": {
                "name": "WPS 文字",
                "category": "办公文档",
                "launches": launches,
                "seconds": launches * 30.0,
            }
        },
        "writing": {"words": words, "seconds": seconds},
        "agent": {"sessions": 0, "completed": 0, "busy_seconds": 0.0, "providers": {}},
    }


def report_store(tmp_path: Path) -> WeeklyReportStore:
    store = WeeklyReportStore(tmp_path / "weekly_report.json", now=ts(2026, 12, 14))
    store.days = {
        "2026-12-08": day(words=120, seconds=40, launches=1),
        "2026-12-14": day(words=260, seconds=80, launches=2),
        "2026-12-21": day(words=400, seconds=120, launches=3),
    }
    for key, stamp in (("2026-W50", ts(2026, 12, 14)), ("2026-W51", ts(2026, 12, 21)), ("2026-W52", ts(2026, 12, 28))):
        report = store._build_report(key, stamp)
        assert report is not None
        store.reports[key] = report
    assert store.set_message("2026-W52", "上周写的话") is True
    return store


def quoted_report_store(tmp_path: Path) -> WeeklyReportStore:
    store = report_store(tmp_path)
    # W52 的回顾承接的是 W52 开头留下的留言；这里直接补上，避免依赖另一周。
    store.reports["2026-W52"]["from_previous_message"] = "上周写的话"
    return store


def test_refresh_and_theme_rebuild_keep_unsaved_draft(qapp, tmp_path):
    store = report_store(tmp_path)
    page = WeeklyPage(store)
    try:
        page.refresh()
        assert page.view_key == "2026-W52"
        old_edit = page._message_edit
        old_edit.setPlainText("还没写完的话")
        assert page._message_dirty is True
        assert page._message_count.text().startswith("6 /")
        store.reports["2026-W52"]["updated_at"] = "not-a-date"
        page.refresh()
        assert page._message_edit is not old_edit
        assert page._message_edit.toPlainText() == "还没写完的话"
        assert page._message_dirty is True
        assert page._message_count.text().startswith("6 /")
        assert store.message_for_week("2026-W53") == ""
        footer = [label.text() for label in page.findChildren(QLabel) if "更新于" in label.text()]
        assert footer and "更新于 --。" in footer[0]
        # 保存后的文本刷新回来仍来自账本，不把保存误当成命令行 dirty。
        assert page.save_message() is True
        page.refresh()
        assert page._message_edit.toPlainText() == "还没写完的话"
        assert page._message_dirty is False
        assert store.message_for_week("2026-W53") == "还没写完的话"
    finally:
        page.deleteLater()
        qapp.processEvents()


def test_copy_export_switch_and_hide_flush_dirty_message(qapp, tmp_path):
    store = report_store(tmp_path)
    page = WeeklyPage(store)
    try:
        page.refresh()
        edit = page._message_edit
        edit.setPlainText("复制前先保存")
        assert page.copy_markdown() is True
        assert page._message_dirty is False
        assert "给下周留一句话" in QApplication.clipboard().text()
        assert store.message_for_week("2026-W53") == "复制前先保存"

        edit.setPlainText("导出前也保存")
        output = tmp_path / "周报.md"
        assert page.export_to(output) is True
        assert store.message_for_week("2026-W53") == "导出前也保存"
        exported = output.read_text(encoding="utf-8")
        assert "第 52 周回顾" in exported and "给下周留一句话" in exported

        edit.setPlainText("切周前保存")
        page.step_week(-1)
        assert page.view_key == "2026-W51"
        assert store.message_for_week("2026-W53") == "切周前保存"
        assert page._message_edit.toPlainText() == "上周写的话"
        assert page._message_dirty is False

        page._message_edit.setPlainText("离开页面前保存")
        page.show()
        qapp.processEvents()
        page.hide()
        qapp.processEvents()
        assert store.message_for_week("2026-W52") == "离开页面前保存"
    finally:
        page.hide()
        page.deleteLater()
        qapp.processEvents()


def test_failed_save_keeps_draft_and_blocks_other_actions(qapp, tmp_path, monkeypatch):
    store = report_store(tmp_path)
    page = WeeklyPage(store)
    notices: list[tuple[str, bool]] = []
    page.notice.connect(lambda message, ok: notices.append((message, ok)))
    try:
        page.refresh()
        original_clipboard = QApplication.clipboard().text()
        output = tmp_path / "不能假装导出.md"
        monkeypatch.setattr(store, "save", lambda: False)
        page._message_edit.setPlainText("这句不能丢")
        assert page.save_message() is False
        assert page._message_dirty is True
        assert page._message_edit.toPlainText() == "这句不能丢"
        assert store.message_for_week("2026-W53") == ""
        assert ("留言保存失败，草稿已保留", False) in notices

        assert page.copy_markdown() is False
        assert QApplication.clipboard().text() == original_clipboard
        assert page.export_to(output) is False and not output.exists()
        page.step_week(-1)
        assert page.view_key == "2026-W52"
        assert page._message_edit.toPlainText() == "这句不能丢" and page._message_dirty is True
        page.refresh()
        assert page._message_edit.toPlainText() == "这句不能丢" and page._message_dirty is True

        monkeypatch.setattr(store, "save", lambda: WeeklyReportStore.save(store))
        assert page.commit_pending_message() is True
        assert page._message_dirty is False
        assert store.message_for_week("2026-W53") == "这句不能丢"
    finally:
        page.deleteLater()
        qapp.processEvents()


def test_report_metrics_follow_width_without_losing_the_last_column(qapp, tmp_path):
    store = report_store(tmp_path)
    page = WeeklyPage(store)
    try:
        page.refresh()
        page.resize(1100, 900)
        page.show()
        qapp.processEvents()
        wide = page._metrics
        assert wide._compact is False
        assert [wide._layout.columnStretch(index) for index in range(3)] == [1, 1, 1]

        page.resize(760, 900)
        qapp.processEvents()
        assert wide._compact is True
        assert [wide._layout.columnStretch(index) for index in range(3)] == [1, 0, 0]
        assert [block.width() for block in wide._blocks][0] > 500

        page.resize(1100, 900)
        qapp.processEvents()
        assert wide._compact is False
        assert [wide._layout.columnStretch(index) for index in range(3)] == [1, 1, 1]
        assert all(block.width() > 250 for block in wide._blocks)
    finally:
        page.hide()
        page.deleteLater()
        qapp.processEvents()


def test_long_response_and_message_grow_without_clipping(qapp, tmp_path):
    store = quoted_report_store(tmp_path)
    page = WeeklyPage(store)
    try:
        page.refresh()
        page.resize(1040, 900)
        page.show()
        qapp.processEvents()
        QTest.qWait(20)
        response = page._response_edit
        message = page._message_edit
        page._response_buttons["some"].click()
        qapp.processEvents()
        assert response.height() == 54 and message.height() == 76

        # 160 字上限内三行 52 个汉字：宽页一行放得下，760 宽的页里必须折行。
        response_text = "\n".join(["长" * 52] * 3)
        message_text = "\n".join(
            f"给下周的留言第 {index} 行，需要完整显示到这一句结尾。" for index in range(1, 5)
        )
        assert len(response_text) <= MAX_RESPONSE_CHARS and len(message_text) <= 160
        response.setPlainText(response_text)
        message.setPlainText(message_text)
        qapp.processEvents()
        QTest.qWait(100)
        qapp.processEvents()
        taller_response = response.height()
        taller_message = message.height()
        assert taller_response > 54 and taller_message > 76
        for edit in (response, message):
            assert edit.verticalScrollBar().maximum() == 0
            end = QTextCursor(edit.document())
            end.movePosition(QTextCursor.End)
            assert edit.cursorRect(end).bottom() < edit.viewport().height()

        # 页身变窄后多换几行，输入框必须继续跟着长高；短文本再回到最小高度。
        page.resize(760, 900)
        qapp.processEvents()
        QTest.qWait(100)
        qapp.processEvents()
        assert response.height() > taller_response
        assert message.height() >= taller_message
        response.clear()
        message.clear()
        qapp.processEvents()
        QTest.qWait(100)
        qapp.processEvents()
        assert response.height() == 54 and message.height() == 76
    finally:
        page.hide()
        page.deleteLater()
        qapp.processEvents()


def test_partial_coverage_hint_is_not_repeated_in_footer(qapp, tmp_path):
    store = quoted_report_store(tmp_path)
    report = store.reports["2026-W52"]
    report["coverage_partial"] = True
    report["coverage_note"] = "这份回顾根据启用前的已有记录生成，早期缺口可能让部分合计偏低。"
    page = WeeklyPage(store)
    try:
        page.refresh()
        texts = [label.text() for label in page.findChildren(QLabel)]
        assert sum(text.count(report["coverage_note"]) for text in texts) == 1
        assert any(text.startswith("覆盖提示 · ") for text in texts)
        footer = next(text for text in texts if "更新于" in text)
        assert footer.startswith("更新于 ") and report["coverage_note"] not in footer
        # 普通周仍保留口径说明，只出现一次。
        page.step_week(-1)
        normal_texts = [label.text() for label in page.findChildren(QLabel)]
        normal_report = store.reports[page.view_key]
        assert normal_report["coverage_partial"] is False
        assert sum(text.count(normal_report["coverage_note"]) for text in normal_texts) == 1
    finally:
        page.deleteLater()
        qapp.processEvents()


def test_response_panel_toggle_draft_refresh_save_and_clear(qapp, tmp_path):
    store = quoted_report_store(tmp_path)
    page = WeeklyPage(store)
    notices: list[tuple[str, bool]] = []
    page.notice.connect(lambda message, ok: notices.append((message, ok)))
    try:
        page.refresh()
        assert page.view_key == "2026-W52"
        assert page.findChild(weekly_ui.QFrame, "weeklyResponse") is not None
        assert set(page._response_buttons) == {"continuing", "some", "letting_go"}
        assert page.response_status() == ""
        assert page._response_edit.toPlainText() == ""
        assert page._response_clear_button.isHidden() is True

        page._response_buttons["some"].click()
        assert page.response_status() == "some"
        assert page._response_buttons["some"].isChecked() is True
        assert page._response_dirty is True
        assert page._response_clear_button.isHidden() is False
        page._response_edit.setPlainText("补" * (MAX_RESPONSE_CHARS + 8))
        assert len(page._response_edit.toPlainText()) == MAX_RESPONSE_CHARS
        assert page._response_count.text() == f"{MAX_RESPONSE_CHARS} / {MAX_RESPONSE_CHARS}"
        assert store.response_for_week("2026-W52") is None

        # 重建页面时未保存的选项与正文都留下；不误报为已保存。
        page.refresh()
        assert page.response_status() == "some"
        assert page._response_buttons["some"].isChecked() is True
        assert page.response_text() == "补" * MAX_RESPONSE_CHARS
        assert page._response_dirty is True
        assert page._response_stored is False
        assert store.response_for_week("2026-W52") is None
        assert page.save_response() is True
        assert store.response_for_week("2026-W52") == {
            "status": "some",
            "text": "补" * MAX_RESPONSE_CHARS,
        }
        assert page._response_dirty is False
        assert ("回应已保存", True) in notices

        page.refresh()
        assert page.response_status() == "some"
        assert page.response_text() == "补" * MAX_RESPONSE_CHARS
        assert page._response_stored is True
        page._response_buttons["some"].click()
        assert page.response_status() == ""
        assert page._response_buttons["some"].isChecked() is False
        page._response_buttons["continuing"].click()
        assert page.clear_response() is True
        assert store.response_for_week("2026-W52") is None
        assert page.response_status() == ""
        assert page.response_text() == "" and page._response_dirty is False
        assert ("回应已清除", True) in notices
        # 清除不是另一份“已存空回应”。
        assert store.responses == {}
    finally:
        page.deleteLater()
        qapp.processEvents()


def test_response_save_failure_keeps_draft_and_blocks_copy_and_export(qapp, tmp_path, monkeypatch):
    store = quoted_report_store(tmp_path)
    assert store.set_response("2026-W52", "continuing", "原来写下的回应") is True
    page = WeeklyPage(store)
    notices: list[tuple[str, bool]] = []
    page.notice.connect(lambda message, ok: notices.append((message, ok)))
    try:
        page.refresh()
        assert page.response_status() == "continuing"
        assert page.response_text() == "原来写下的回应"
        page._response_buttons["letting_go"].click()
        page._response_edit.setPlainText("新写的，但还写不进磁盘")
        monkeypatch.setattr(store, "save", lambda: False)
        assert page.save_response() is False
        assert page._response_dirty is True
        assert page.response_status() == "letting_go"
        assert page.response_text() == "新写的，但还写不进磁盘"
        assert store.response_for_week("2026-W52") == {
            "status": "continuing",
            "text": "原来写下的回应",
        }
        assert ("回应保存失败，草稿已保留", False) in notices
        original_clipboard = QApplication.clipboard().text()
        assert page.copy_markdown() is False
        assert QApplication.clipboard().text() == original_clipboard
        for suffix, fmt in ((".md", "md"), (".html", "html"), (".png", "png")):
            output = tmp_path / f"失败{suffix}"
            assert page.export_to(output, fmt=fmt) is False
            assert not output.exists()
        page.step_week(-1)
        assert page.view_key == "2026-W52"
        page.refresh()
        assert page.response_status() == "letting_go"
        assert page.response_text() == "新写的，但还写不进磁盘"
        assert page._response_dirty is True

        monkeypatch.setattr(store, "save", lambda: WeeklyReportStore.save(store))
        assert page.commit_pending_message() is True
        assert page._response_dirty is False
        assert store.response_for_week("2026-W52")["status"] == "letting_go"
    finally:
        page.deleteLater()
        qapp.processEvents()


def test_archive_rows_open_history_and_keyboard_navigation(qapp, tmp_path):
    store = quoted_report_store(tmp_path)
    assert store.set_response("2026-W51", "continuing", "还在补实验") is True
    page = WeeklyPage(store)
    changed: list[bool] = []
    page.dataChanged.connect(lambda: changed.append(True))
    try:
        page.refresh()
        rows = page.findChildren(weekly_ui.QPushButton, "weeklyArchiveRow")
        assert len(rows) == 2
        assert "第 51 周" in rows[0].text()
        assert "我的回应：还在做" in rows[0].text()
        assert "第 50 周" in rows[1].text()
        rows[0].click()
        qapp.processEvents()
        assert page.view_key == "2026-W51"
        assert "第 51 周" in page.week_label.text()
        # 打开旧周只读快照，不改它的数字；往期目录换成另外两期。
        other_rows = page.findChildren(weekly_ui.QPushButton, "weeklyArchiveRow")
        assert len(other_rows) == 2
        assert "第 52 周" in other_rows[0].text() and "第 50 周" in other_rows[1].text()
        page.open_week("2026-W50")
        assert page.view_key == "2026-W50"
        assert page.open_week("2026-W50") is False
        assert page.open_week("not-a-week") is False
        assert page.view_key == "2026-W50"

        # 键盘左右键翻周；在有焦点的输入框里方向键不能抢走光标操作。
        QTest.keyClick(page, Qt.Key_Right)
        assert page.view_key == "2026-W51"
        QTest.keyClick(page, Qt.Key_Left)
        assert page.view_key == "2026-W50"
        page.step_week(1)
        page.step_week(1)
        assert page.view_key == "2026-W52"
        assert page._response_edit is not None
        page._response_edit.setFocus()
        page.show()
        qapp.processEvents()
        page._response_edit.setFocus()
        qapp.processEvents()
        QTest.keyClick(page._response_edit, Qt.Key_Right)
        assert page.view_key == "2026-W52"

        # 从最新一周往回翻，以及焦点停在方向按钮上时也能继续翻。
        QTest.keyClick(page.prev_button, Qt.Key_Left)
        assert page.view_key == "2026-W51"
        QTest.keyClick(page.next_button, Qt.Key_Right)
        assert page.view_key == "2026-W52"
        QTest.keyClick(page.next_button, Qt.Key_Left)
        assert page.view_key == "2026-W51"
        # 从往期目录直接跳回最新，并带回已读状态变化。
        assert page.open_week("2026-W52") is True
        assert page.view_key == "2026-W52"
        assert page.store.report("2026-W52")["seen"] is True
        assert changed

        # 档案按钮也先保存当前周写给下一周的草稿，再打开别的周。
        page._message_edit.setPlainText("离开旧周前保存")
        assert page.open_week("2026-W51") is True
        assert page.view_key == "2026-W51"
        assert store.message_for_week("2026-W53") == "离开旧周前保存"
        assert page._message_dirty is False
    finally:
        page.hide()
        page.deleteLater()
        qapp.processEvents()


def test_choose_export_commits_both_drafts_uses_dialog_choice_and_adds_extension(qapp, tmp_path, monkeypatch):
    store = quoted_report_store(tmp_path)
    page = WeeklyPage(store)
    try:
        page.refresh()
        page._response_buttons["some"].click()
        page._response_edit.setPlainText("导出前保存的回应")
        page._message_edit.setPlainText("导出前保存的下一句")
        assert page._response_dirty and page._message_dirty
        assert store.response_for_week("2026-W52") is None
        assert store.message_for_week("2026-W53") == ""

        import ui.weekly_page as module

        created = {}

        class FakeDialog:
            def __init__(self, parent=None):
                created["dialog"] = self
                self.selected_format = "html"
                self.include_messages = False
                self.include_tool_names = False

            def exec(self):
                return QDialog.Accepted

            def deleteLater(self):
                pass

        class FakeFileDialog:
            calls = []

            @staticmethod
            def getSaveFileName(*args, **kwargs):
                FakeFileDialog.calls.append((args, kwargs))
                return str(tmp_path / "我选的周报"), "可打印网页"

        monkeypatch.setattr(module, "WeeklyExportDialog", FakeDialog)
        monkeypatch.setattr(module, "QFileDialog", FakeFileDialog)
        assert page.choose_export() is True
        assert store.response_for_week("2026-W52")["text"] == "导出前保存的回应"
        assert store.message_for_week("2026-W53") == "导出前保存的下一句"
        output = tmp_path / "我选的周报.html"
        assert output.is_file()
        text = output.read_text(encoding="utf-8")
        assert "导出前保存的回应" not in text
        assert "导出前保存的下一句" not in text
        assert "上周写的话" not in text
        assert "WPS" not in text and "codex" not in text
        assert "<strong>400</strong>" in text
        # 按选中格式的建议名与过滤器弹保存框，后缀由页面补齐。
        assert FakeFileDialog.calls[0][0][3].startswith("可打印网页")
        assert FakeFileDialog.calls[0][0][2].endswith("黄拉丁周报-2026-W52.html")
    finally:
        page.deleteLater()
        qapp.processEvents()
