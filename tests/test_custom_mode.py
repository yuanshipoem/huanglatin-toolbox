from __future__ import annotations

from PySide6.QtCore import QMimeData, QPointF
from PySide6.QtWidgets import QMessageBox

from core.models import Category, Tool
from ui.main_window import favorite_first
from ui.widgets import CATEGORY_MIME, TOOL_MIME, CategoryButton, CategoryDialog, ToolCard, ToolDialog


def test_tool_card_edit_badge_is_inside_card(qapp):
    category = Category(id="c1", name="测试分类")
    tool = Tool(id="t1", name="测试工具", path="C:/x.exe")
    card = ToolCard(tool, category, custom_mode=True)
    assert card.rect().contains(card._edit_badge_rect())


def test_tool_card_hover_animation_keeps_shadow_static(qapp):
    """悬停只重绘自绘部分；逐帧改阴影会迫使整个网格重绘，曾导致明显掉帧。"""
    category = Category(id="c1", name="测试分类")
    tool = Tool(id="t1", name="测试工具", path="C:/x.exe")
    card = ToolCard(tool, category)
    effect = card.graphicsEffect()
    before = (effect.blurRadius(), effect.offset(), effect.color().getRgb())
    card._apply_lift(1.0)
    after = (effect.blurRadius(), effect.offset(), effect.color().getRgb())
    assert before == after
    assert card._hover_p == 1.0


def test_tool_and_category_dialogs_require_names(qapp, monkeypatch):
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *args, **kwargs: warnings.append(args[1:3]) or QMessageBox.Ok),
    )
    category = Category(id="c1", name="测试分类")
    tool_dialog = ToolDialog([category], category.id)
    tool_dialog.name_edit.setText("   ")
    tool_dialog.accept()
    assert tool_dialog.result() == 0

    category_dialog = CategoryDialog()
    category_dialog.name_edit.setText("")
    category_dialog.accept()
    assert category_dialog.result() == 0
    assert len(warnings) == 2


class _DropEvent:
    def __init__(self, mime: QMimeData, x: float, y: float):
        self._mime = mime
        self._point = QPointF(x, y)
        self.accepted = False

    def mimeData(self):
        return self._mime

    def position(self):
        return self._point

    def acceptProposedAction(self):
        self.accepted = True

    def ignore(self):
        self.accepted = False


def test_tool_card_drop_emits_reorder_with_side(qapp):
    category = Category(id="c1", name="测试分类")
    source = Tool(id="t1", name="源工具")
    target = Tool(id="t2", name="目标工具")
    card = ToolCard(target, category, custom_mode=True)
    events = []
    card.reorderRequested.connect(lambda *args: events.append(args))

    mime = QMimeData()
    mime.setData(TOOL_MIME, source.id.encode("utf-8"))
    right = _DropEvent(mime, card.width() - 4, card.height() / 2)
    card.dropEvent(right)
    assert right.accepted is True
    assert events == [("t1", "t2", True)]

    left = _DropEvent(mime, 4, card.height() / 2)
    card.dragMoveEvent(left)
    card.dropEvent(left)
    assert events[-1] == ("t1", "t2", False)


def test_category_button_drop_emits_reorder(qapp):
    source = Category(id="c1", name="源分类")
    target = Category(id="c2", name="目标分类")
    button = CategoryButton(target, custom_mode=True)
    events = []
    button.reorderRequested.connect(lambda *args: events.append(args))

    mime = QMimeData()
    mime.setData(CATEGORY_MIME, source.id.encode("utf-8"))
    lower = _DropEvent(mime, 20, button.height() - 2)
    button.dragMoveEvent(lower)
    button.dropEvent(lower)
    assert lower.accepted is True
    assert events == [("c1", "c2", True)]

    upper = _DropEvent(mime, 20, 2)
    button.dragMoveEvent(upper)
    button.dropEvent(upper)
    assert events[-1] == ("c1", "c2", False)


def test_favorite_first_keeps_relative_order(qapp):
    category = Category(id="c1", name="测试分类")
    tools = [
        Tool(id="t1", name="A", favorite=True),
        Tool(id="t2", name="B"),
        Tool(id="t3", name="C", favorite=True),
        Tool(id="t4", name="D"),
    ]
    entries = [(category, tool) for tool in tools]
    assert [tool.id for _category, tool in favorite_first(entries)] == ["t1", "t3", "t2", "t4"]
