from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from core.clipboard import ClipboardStore
from core.verification_codes import CodeSnapshot, VerificationCode
from ui.clipboard_panel import ClipboardPanel


def _press(panel: ClipboardPanel, key: Qt.Key) -> None:
    panel.keyPressEvent(QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier))


def _panel(tmp_path: Path) -> ClipboardPanel:
    store = ClipboardStore(tmp_path / "clipboard_history.json")
    store.record("第一段", "", "备忘录")
    store.record("第二段", "", "备忘录")
    store.record("第三段", "", "备忘录")
    return ClipboardPanel(store)


def test_keyboard_navigation_and_paste(qapp, tmp_path: Path):
    panel = _panel(tmp_path)
    assert panel._selected == 0

    _press(panel, Qt.Key_Down)
    assert panel._selected == 1
    _press(panel, Qt.Key_End)
    assert panel._selected == 2
    _press(panel, Qt.Key_Down)
    assert panel._selected == 2
    _press(panel, Qt.Key_Home)
    assert panel._selected == 0

    picked = []
    panel._on_pick = lambda index: picked.append(index)  # type: ignore[method-assign]
    _press(panel, Qt.Key_Return)
    assert picked == [0]
    panel._selected = 1
    _press(panel, Qt.Key_Enter)
    assert picked == [0, 1]


def test_pin_shortcut_toggles_and_keeps_selection(qapp, tmp_path: Path):
    panel = _panel(tmp_path)
    panel._selected = 2
    _press(panel, Qt.Key_P)
    assert panel.store.pinned_count() == 1
    assert panel.store.items[0]["text"] == "第一段"
    assert panel._selected == 0
    assert panel._group_count == 2  # 置顶分组 + 历史分组

    _press(panel, Qt.Key_P)  # 再按一次取消置顶
    assert panel.store.pinned_count() == 0
    assert panel._selected == 0
    assert panel._group_count == 0


def test_escape_closes_panel(qapp, tmp_path: Path):
    panel = _panel(tmp_path)
    panel._visible = True
    _press(panel, Qt.Key_Escape)
    assert panel._visible is False


def test_search_source_filter_and_delete(qapp, tmp_path: Path):
    store = ClipboardStore(tmp_path / "clipboard_history.json")
    store.record("黄拉丁发布说明", "", "编辑器")
    store.record("天气截图说明", "", "浏览器")
    store.record("黄拉丁版本号", "", "编辑器")
    panel = ClipboardPanel(store)
    assert [row.index for row in panel._rows] == [0, 1, 2]

    panel.search_edit.setText("黄拉丁")
    assert [row.index for row in panel._rows] == [0, 2]
    assert panel.count_label.text().startswith("匹配 2/3")

    panel._on_delete(0)
    assert [it["text"] for it in store.items] == ["天气截图说明", "黄拉丁发布说明"]
    assert [row.index for row in panel._rows] == [1]

    panel.search_edit.clear()
    idx = panel.source_combo.findData("浏览器")
    assert idx > 0
    panel.source_combo.setCurrentIndex(idx)
    assert [store.items[r.index]["source"] for r in panel._rows] == ["浏览器"]


def _snapshot(codes: tuple[VerificationCode, ...], status: str = "ok") -> CodeSnapshot:
    return CodeSnapshot(status, codes, "已读取" if codes else "暂无有效验证码", checked_at=1000.0)


def _code(code: str = "654321", start: float = 1000.0, ttl: float = 125.0) -> VerificationCode:
    return VerificationCode(code, "测试银行", start, start + ttl)


def _wait_until(qapp, predicate, timeout: float = 2.0) -> None:
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.005)
    qapp.processEvents()
    assert predicate()


def test_otp_cards_render_countdown_without_rebuilding_and_expire(qapp, tmp_path: Path):
    store = ClipboardStore(tmp_path / "clipboard_history.json")
    clock = [1000.0]
    panel = ClipboardPanel(store, code_clock=lambda: clock[0])
    panel._visible = True
    panel.show()
    base_height = panel.height()

    codes = (_code("654321"), _code("777777", start=990.0, ttl=120.0))
    panel._show_phone_snapshot(_snapshot(codes))
    assert not panel.phone_codes_section.isHidden()
    assert [card.code_label.text() for card in panel._otp_cards] == ["654321", "777777"]
    assert panel._otp_cards[0].count_label.text() == "剩余 02:05"
    assert panel._otp_cards[1].count_label.text() == "剩余 01:50"
    assert panel.height() > base_height
    cards_before = list(panel._otp_cards)

    clock[0] = 1030.0
    panel._show_phone_snapshot(_snapshot(codes))
    assert panel._otp_cards == cards_before
    assert panel._otp_cards[0].count_label.text() == "剩余 01:35"
    assert panel._otp_cards[1].count_label.text() == "剩余 01:20"

    # 第二条在 1110 秒到期，必须单独消失；第一条仍保留。
    clock[0] = 1111.0
    panel._tick_phone_cards()
    assert not panel.phone_codes_section.isHidden()
    assert [card.code_label.text() for card in panel._otp_cards] == ["654321"]

    clock[0] = 1126.0
    panel._tick_phone_cards()
    assert panel.phone_codes_section.isHidden()
    assert panel._otp_cards == []
    assert panel.height() == base_height

    # 临时失败也只收起验证码区，不清空普通剪贴板历史。
    panel._show_phone_snapshot(_snapshot((_code("888888"),)))
    panel._show_phone_snapshot(CodeSnapshot("error", message="读取失败", checked_at=1200.0))
    assert panel.phone_codes_section.isHidden()
    assert panel._otp_cards == []
    panel.hide_panel()
    panel.close()


def test_otp_card_pick_copies_without_history_and_hides(qapp, tmp_path: Path):
    store = ClipboardStore(tmp_path / "clipboard_history.json")
    store.record("普通剪贴内容", "", "编辑器")
    panel = ClipboardPanel(store, code_clock=lambda: 1000.0)
    panel._visible = True
    panel.show()
    panel._show_phone_snapshot(_snapshot((_code("654321"),)))
    panel._paste_target = 0

    panel._otp_cards[0]._emit_pick()
    assert QApplication.clipboard().text() == "654321"
    assert [item["text"] for item in store.items] == ["普通剪贴内容"]
    assert panel._visible is False
    assert panel.phone_codes_section.isHidden()
    assert panel._otp_cards == []
    assert store.poll_current() is False
    files = list(tmp_path.rglob("*"))
    assert not any(path.is_file() and b"654321" in path.read_bytes() for path in files)
    panel.close()


class _BlockingReader:
    def __init__(self, snapshots: list[CodeSnapshot]):
        self.snapshots = snapshots
        self.calls = 0
        self.started = [threading.Event(), threading.Event()]
        self.release = [threading.Event(), threading.Event()]

    def read(self) -> CodeSnapshot:
        index = self.calls
        self.calls += 1
        self.started[index].set()
        self.release[index].wait(2.0)
        return self.snapshots[index]


def test_background_reader_single_flight_and_stale_response_ignored(qapp, tmp_path: Path):
    store = ClipboardStore(tmp_path / "clipboard_history.json")
    reader = _BlockingReader(
        [_snapshot((_code("111111"),)), _snapshot((_code("222222"),))]
    )
    panel = ClipboardPanel(store, code_reader=reader, code_clock=lambda: 1000.0)
    panel.show_panel()
    assert reader.started[0].wait(1.0)
    panel._request_phone_codes()  # 正在读时再次触发不应另开线程
    assert reader.calls == 1

    # 隐藏后旧结果作废；再次显示会发出新一轮请求。
    panel.hide_panel()
    panel.show_panel()
    assert reader.started[1].wait(1.0)
    reader.release[0].set()
    _wait_until(qapp, lambda: panel._otp_cards == [])
    assert panel._phone_snapshot is None

    reader.release[1].set()
    _wait_until(qapp, lambda: len(panel._otp_cards) == 1)
    assert panel._otp_cards[0].code_label.text() == "222222"
    assert panel._phone_loading is False
    assert reader.calls == 2
    panel.hide_panel()
    panel.close()


def test_reader_exception_and_missing_reader_fail_silently(qapp, tmp_path: Path, monkeypatch):
    store = ClipboardStore(tmp_path / "clipboard_history.json")

    class BrokenReader:
        def read(self) -> CodeSnapshot:
            raise RuntimeError("不能出现在界面或日志里的内部信息")

    panel = ClipboardPanel(store, code_reader=BrokenReader(), code_clock=lambda: 1000.0)
    panel.show_panel()
    _wait_until(qapp, lambda: panel._phone_loading is False)
    assert panel._phone_snapshot is not None
    assert panel._phone_snapshot.status == "error"
    assert "内部信息" not in panel._phone_snapshot.message
    assert panel._otp_cards == []
    panel.hide_panel()
    panel.close()

    broken_import = ClipboardPanel(store, code_clock=lambda: 1000.0)
    # 未安装读取组件时，延迟导入失败只变成 unavailable，不抛到 Qt 槽里。
    import builtins

    real_import = builtins.__import__

    def fail_uia(name, *args, **kwargs):
        if name == "core.phone_link":
            raise ImportError("simulated missing reader")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fail_uia)
    broken_import._visible = True
    broken_import._request_phone_codes()
    assert broken_import._phone_snapshot.status == "unavailable"
    assert broken_import._otp_cards == []
    broken_import.hide_panel()
    broken_import.close()
