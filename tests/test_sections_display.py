from __future__ import annotations

from pathlib import Path

from core.models import Catalog, Category, Section, Tool
from core.storage import atomic_write_json
from ui.settings_dialogs import AppSettingsDialog
from ui.widgets import CategoryDialog, ToolCard, ToolDialog


def _catalog(tmp_path: Path) -> Catalog:
    default = tmp_path / "tools.json"
    atomic_write_json(default, {"version": 1, "categories": []})
    return Catalog(default, tmp_path / "user_tools.json", tmp_path / "state.json")


def test_catalog_sections_crud_and_tool_cleanup(tmp_path: Path):
    catalog = _catalog(tmp_path)
    category = catalog.add_category(
        "写作",
        sections=[Section(id="s1", name="材料"), Section(id="s2", name="稿件")],
    )
    catalog.add_tool(
        category.id,
        Tool(id="t1", name="模板.docx", path="C:/模板.docx", section_id="s1"),
    )
    catalog.add_tool(
        category.id,
        Tool(id="t2", name="旧稿", path="C:/旧稿.docx", section_id="s2"),
    )

    assert catalog.move_section(category.id, "s2", -1) is True
    assert [section.id for section in catalog.category(category.id).sections] == ["s2", "s1"]
    assert catalog.update_section(category.id, "s1", name="素材").name == "素材"

    assert catalog.move_tool_to("t1", "t2", True) is True
    assert next(
        tool for tool in catalog.category(category.id).tools if tool.id == "t1"
    ).section_id == "s2"

    assert catalog.remove_section(category.id, "s2") is True
    refreshed = catalog.category(category.id)
    assert [section.id for section in refreshed.sections] == ["s1"]
    for tool_id in ("t1", "t2"):
        assert next(tool for tool in refreshed.tools if tool.id == tool_id).section_id == ""

    reloaded = Catalog(tmp_path / "tools.json", tmp_path / "user_tools.json", tmp_path / "state.json")
    assert [section.name for section in reloaded.category(category.id).sections] == ["素材"]
    assert next(tool for tool in reloaded.category(category.id).tools if tool.id == "t2").section_id == ""


def test_category_dialog_round_trips_sections(qapp):
    category = Category(id="c1", name="写作", sections=[Section(id="s1", name="材料")])
    dialog = CategoryDialog(category)
    dialog.sections.append(Section(id="s2", name="稿件", description="定稿"))
    result = dialog.result_category()
    assert [(section.id, section.name, section.description) for section in result.sections] == [
        ("s1", "材料", ""),
        ("s2", "稿件", "定稿"),
    ]


def test_tool_dialog_keeps_selected_section_and_returns_it(qapp):
    category = Category(
        id="c1",
        name="写作",
        sections=[Section(id="s1", name="材料"), Section(id="s2", name="稿件")],
    )
    tool = Tool(id="t1", name="模板.docx", path="C:/模板.docx", section_id="s2")
    dialog = ToolDialog([category], category.id, tool, section_id="s2")
    assert dialog.section_combo.count() == 3
    assert dialog.selected_section_id == "s2"
    assert dialog.result_tool().section_id == "s2"
    dialog.section_combo.setCurrentIndex(dialog.section_combo.findData("s1"))
    assert dialog.result_tool().section_id == "s1"


def test_tool_card_supports_list_mode_and_card_sizes(qapp):
    category = Category(id="c1", name="写作")
    tool = Tool(id="t1", name="模板", path="C:/模板.docx")
    small = ToolCard(tool, category, card_size="small")
    large = ToolCard(tool, category, card_size="large")
    listed = ToolCard(tool, category, list_mode=True)
    assert small.width() < large.width()
    assert small.height() < large.height()
    assert listed.height() == 70


def test_settings_dialog_returns_tool_view_and_card_size(qapp):
    dialog = AppSettingsDialog(
        "黄拉丁工具箱",
        "TOOLS",
        ui={"tool_view": "list", "card_size": "large"},
    )
    result = dialog.result()
    assert result["tool_view"] == "list"
    assert result["card_size"] == "large"
    dialog.tool_view_segment.set_current(0)
    dialog.card_size_segment.set_current(0)
    assert dialog.result()["tool_view"] == "grid"
    assert dialog.result()["card_size"] == "small"
