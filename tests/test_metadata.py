from __future__ import annotations

import sys
from pathlib import Path

import pytest

from core.metadata import ProgramMetadata, program_fields, read_program_metadata
from core.models import Category, Tool
from ui.widgets import ToolDialog


def test_program_metadata_maps_fields_to_tool_info():
    metadata = ProgramMetadata(
        product_name="Microsoft® Windows® Operating System",
        file_description="记事本",
        product_version="10.0.26100.9949",
        file_version="10.0.26100.9949 (WinBuild.160101.0800)",
        company="Microsoft Corporation",
        copyright="© Microsoft Corporation. All rights reserved.",
    )
    assert metadata.display_name("notepad") == "记事本"
    assert metadata.description_for("记事本") == "Microsoft Corporation 出品"
    assert metadata.version_label() == "10.0.26100.9949"
    detail = metadata.detail_text()
    assert "记事本" in detail
    assert "发行商：Microsoft Corporation" in detail
    assert "文件版本：10.0.26100.9949 (WinBuild.160101.0800)" in detail
    assert "版权：© Microsoft Corporation. All rights reserved." in detail


def test_program_metadata_uses_distinct_product_name():
    metadata = ProgramMetadata(
        product_name="7-Zip",
        file_description="7-Zip File Manager",
        company="Igor Pavlov",
    )
    assert metadata.display_name("7zFM") == "7-Zip File Manager"
    assert metadata.description_for("7-Zip File Manager") == "7-Zip"


def test_program_fields_keeps_full_folder_name(tmp_path):
    folder = tmp_path / "My.Tools"
    folder.mkdir()
    assert program_fields(folder)["name"] == "My.Tools"


def test_program_fields_fall_back_to_file_stem(tmp_path):
    exe = tmp_path / "MyTool.exe"
    exe.write_bytes(b"")
    fields = program_fields(exe)
    assert fields["name"] == "MyTool"
    assert fields["description"] == ""
    assert fields["version"] == ""
    assert fields["detail"] == ""


def test_tool_dialog_autofill_only_fills_empty_fields(qapp, tmp_path, monkeypatch):
    exe = tmp_path / "sample.exe"
    exe.write_bytes(b"")
    category = Category(id="c1", name="测试分类")
    dialog = ToolDialog([category], category.id)
    monkeypatch.setattr(
        "ui.widgets.program_fields",
        lambda path: {
            "name": "示例工具",
            "description": "示例出品",
            "version": "2.3.4",
            "detail": "第一行\n第二行",
        },
    )

    dialog.path_edit.setText(str(exe))
    dialog._autofill_from_path()
    assert dialog.name_edit.text() == "示例工具"
    assert dialog.desc_edit.text() == "示例出品"
    assert dialog.version_edit.text() == "2.3.4"
    assert dialog.detail_edit.toPlainText() == "第一行\n第二行"
    assert dialog.icon_picker.value() == dialog.icon_picker.EXE_TOKEN

    # 用户已经手填的内容不能被自动读取覆盖。
    dialog.name_edit.setText("我的名字")
    dialog.version_edit.setText("9.9.9")
    dialog._autofill_from_path()
    assert dialog.name_edit.text() == "我的名字"
    assert dialog.version_edit.text() == "9.9.9"


def test_tool_dialog_fills_blank_info_when_editing_existing_tool(qapp, tmp_path, monkeypatch):
    exe = tmp_path / "sample.exe"
    exe.write_bytes(b"")
    category = Category(id="c1", name="测试分类")
    tool = Tool(id="t1", name="旧条目", category_id=category.id, path=str(exe), icon="")
    monkeypatch.setattr(
        "ui.widgets.program_fields",
        lambda path: {
            "name": "示例工具",
            "description": "示例出品",
            "version": "2.3.4",
            "detail": "第一行\n第二行",
        },
    )

    dialog = ToolDialog([category], category.id, tool)
    assert dialog.name_edit.text() == "旧条目"
    assert dialog.desc_edit.text() == "示例出品"
    assert dialog.version_edit.text() == "2.3.4"
    assert dialog.detail_edit.toPlainText() == "第一行\n第二行"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 版本资源读取")
def test_read_program_metadata_from_python_executable():
    metadata = read_program_metadata(sys.executable)
    assert metadata.version_label()
    assert metadata.display_name("Python")
