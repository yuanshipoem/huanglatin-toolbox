from __future__ import annotations

from PySide6.QtWidgets import QMessageBox

from core.models import Category, Tool
from ui.widgets import CategoryDialog, ToolCard, ToolDialog


def test_tool_card_edit_badge_is_inside_card(qapp):
    category = Category(id="c1", name="测试分类")
    tool = Tool(id="t1", name="测试工具", path="C:/x.exe")
    card = ToolCard(tool, category, custom_mode=True)
    assert card.rect().contains(card._edit_badge_rect())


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
