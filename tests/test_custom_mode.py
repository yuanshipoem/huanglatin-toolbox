from __future__ import annotations

from PySide6.QtCore import QMimeData, QPointF
from PySide6.QtWidgets import QMessageBox

from core.models import Catalog, Category, Tool
from core.storage import atomic_write_json
from ui.main_window import favorite_first
from ui.widgets import (
    CATEGORY_MIME,
    TOOL_MIME,
    AddToolCard,
    CategoryButton,
    CategoryDialog,
    SectionDropPanel,
    ToolCard,
    ToolDialog,
)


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


def test_tool_moves_between_categories_and_sections(tmp_path):
    default = tmp_path / "tools.json"
    atomic_write_json(default, {"version": 1, "categories": [{"id": "d", "name": "默认", "tools": []}]})
    user = tmp_path / "user_tools.json"
    atomic_write_json(
        user,
        {
            "version": 1,
            "categories": [
                {"id": "c1", "name": "分类一", "tools": [
                    {"id": "t1", "name": "A"},
                    {"id": "t2", "name": "B"},
                ]},
                {"id": "c2", "name": "分类二", "sections": [
                    {"id": "s1", "name": "栏一"},
                    {"id": "s2", "name": "栏二"},
                ], "tools": [
                    {"id": "t3", "name": "C", "section_id": "s1"},
                    {"id": "t4", "name": "D", "section_id": "s2"},
                ]},
            ],
        },
    )
    catalog = Catalog(default, user, tmp_path / "state.json")

    # 拖到左侧分类：进目标分类并归到它指定的分栏末尾
    assert catalog.move_tool_to_category("t1", "c2", "s1") is True
    assert [tool.id for tool in catalog.category("c2").tools] == ["t3", "t4", "t1"]
    assert catalog.find_tool("t1")[1].section_id == "s1"
    assert catalog.move_tool_to_category("t1", "c2") is False

    # 拖到分栏空白：归入目标栏；同栏重复拖动不变
    assert catalog.move_tool_to_section("t1", "c2", "s2") is True
    assert catalog.find_tool("t1")[1].section_id == "s2"
    assert catalog.move_tool_to_section("t1", "c2", "s2") is False
    assert catalog.move_tool_to_section("t1", "c2", "unknown") is True
    assert catalog.find_tool("t1")[1].section_id == ""

    # 跨分类拖到某张卡片前后：跟着目标卡片的分类/分栏走
    assert catalog.move_tool_to("t2", "t3", True) is True
    assert catalog.find_tool("t2")[0].id == "c2"
    assert catalog.find_tool("t2")[1].section_id == "s1"
    assert [tool.id for tool in catalog.category("c2").tools] == ["t3", "t2", "t4", "t1"]
    assert catalog.move_tool_to("t2", "t2", True) is False

    reloaded = Catalog(default, user, tmp_path / "state.json")
    assert [tool.id for tool in reloaded.category("c1").tools] == []
    assert [tool.id for tool in reloaded.category("c2").tools] == ["t3", "t2", "t4", "t1"]
    assert reloaded.find_tool("t2")[1].section_id == "s1"


def test_tool_drop_targets_emit_tool_id(qapp):
    category = Category(id="c2", name="目标分类")
    button = CategoryButton(category, custom_mode=True)
    dropped = []
    button.toolDropRequested.connect(lambda *args: dropped.append(args))

    mime = QMimeData()
    mime.setData(TOOL_MIME, b"t1")
    event = _DropEvent(mime, 20, 20)
    button.dragMoveEvent(event)
    assert button._tool_drop_hover is True
    button.dropEvent(event)
    assert event.accepted is True
    assert dropped == [("t1", "c2")]
    assert button._tool_drop_hover is False

    add_card = AddToolCard(category_id="c2")
    emitted = []
    add_card.toolDropped.connect(lambda tool_id: emitted.append(tool_id))
    add_event = _DropEvent(mime, 20, 20)
    add_card.dragEnterEvent(add_event)
    add_card.dragMoveEvent(add_event)
    add_card.dropEvent(add_event)
    assert add_event.accepted is True
    assert emitted == ["t1"]

    panel = SectionDropPanel("s2")
    section_events = []
    panel.toolDropped.connect(lambda *args: section_events.append(args))
    section_event = _DropEvent(mime, 20, 20)
    panel.dragEnterEvent(section_event)
    panel.dragMoveEvent(section_event)
    assert panel._drop_hover is True
    panel.dropEvent(section_event)
    assert section_event.accepted is True
    assert section_events == [("t1", "s2")]
    assert panel._drop_hover is False


def test_tool_drop_targets_ignore_foreign_mime(qapp):
    button = CategoryButton(Category(id="c1", name="分类"), custom_mode=True)
    add_card = AddToolCard(category_id="c1")
    panel = SectionDropPanel("s2")
    mime = QMimeData()
    mime.setData(TOOL_MIME, b"t1")
    mime.setData(CATEGORY_MIME, b"c9")
    # 分类 MIME 仍走分类排序；工具 MIME 外的对象不接
    other = QMimeData()
    other.setText("hello")
    for widget in (add_card, panel):
        event = _DropEvent(other, 10, 10)
        widget.dragEnterEvent(event)
        assert event.accepted is False
    event = _DropEvent(other, 10, 10)
    button.dragMoveEvent(event)
    assert event.accepted is False
