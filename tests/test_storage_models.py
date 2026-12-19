from __future__ import annotations

import json
from pathlib import Path

from core.models import Catalog, Category, Tool
from core.state import StateStore
from core.storage import atomic_write_json, read_json_object


def test_atomic_write_keeps_previous_version_as_backup(tmp_path: Path):
    target = tmp_path / "state.json"
    atomic_write_json(target, {"n": 1})
    atomic_write_json(target, {"n": 2})

    assert json.loads(target.read_text(encoding="utf-8")) == {"n": 2}
    assert json.loads((tmp_path / "state.json.bak").read_text(encoding="utf-8")) == {"n": 1}
    assert not (tmp_path / "state.json.tmp").exists()


def test_read_json_reports_broken_and_bad_root(tmp_path: Path):
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    data, reason = read_json_object(broken)
    assert data is None
    assert "broken.json" in reason and "损坏" in reason

    array = tmp_path / "array.json"
    array.write_text("[1, 2, 3]", encoding="utf-8")
    data, reason = read_json_object(array)
    assert data is None
    assert "顶层不是对象" in reason


def test_catalog_falls_back_and_quarantines_corrupt_user_manifest(tmp_path: Path):
    default = tmp_path / "tools.json"
    atomic_write_json(
        default,
        {
            "version": 1,
            "categories": [
                {"id": "c1", "name": "默认分类", "icon": "grid", "tools": [
                    {"id": "t1", "name": "默认工具", "path": None}
                ]}
            ],
        },
    )
    user = tmp_path / "user_tools.json"
    user.write_text("{broken", encoding="utf-8")

    catalog = Catalog(default, user, tmp_path / "state.json")

    assert [c.name for c in catalog.categories] == ["默认分类"]
    assert catalog.tool_count == 1
    assert any("user_tools.json" in warning for warning in catalog.warnings)
    assert not user.exists()
    assert list(tmp_path.glob("user_tools.corrupt-*.json"))


def test_catalog_uses_user_manifest_and_keeps_ui_in_state(tmp_path: Path):
    default = tmp_path / "tools.json"
    atomic_write_json(default, {"version": 1, "categories": [{"id": "d", "name": "默认", "tools": []}]})
    user = tmp_path / "user_tools.json"
    atomic_write_json(
        user,
        {
            "version": 1,
            "appName": "我的工具箱",
            "settings": {"subtitle": "MY TOOLS"},
            "categories": [
                {"id": "u", "name": "自定义", "icon": "grid", "tools": [
                    {"id": "t", "name": "卷帙", "path": None}
                ]}
            ],
        },
    )
    catalog = Catalog(default, user, tmp_path / "state.json")
    assert catalog.app_name == "我的工具箱"
    assert catalog.subtitle == "MY TOOLS"
    assert [c.name for c in catalog.categories] == ["自定义"]
    assert catalog.tool_count == 1

    before = user.read_text(encoding="utf-8")
    catalog.update_ui({"theme_mode": "dark"})
    assert user.read_text(encoding="utf-8") == before
    assert Catalog(default, user, tmp_path / "state.json").ui["theme_mode"] == "dark"


def test_tool_favorite_roundtrip_and_reorder_persistence(tmp_path: Path):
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
                    {"id": "t3", "name": "C"},
                ]},
                {"id": "c2", "name": "分类二", "tools": [
                    {"id": "t4", "name": "D"},
                ]},
            ],
        },
    )
    catalog = Catalog(default, user, tmp_path / "state.json")

    catalog.update_tool("t2", favorite=True)
    reloaded = Catalog(default, user, tmp_path / "state.json")
    assert reloaded.find_tool("t2")[1].favorite is True
    assert reloaded.find_tool("t1")[1].favorite is False

    assert reloaded.move_tool_to("t3", "t1", False) is True
    assert [t.id for t in reloaded.category("c1").tools] == ["t3", "t1", "t2"]
    assert reloaded.move_tool_to("t3", "t2", True) is True
    assert [t.id for t in reloaded.category("c1").tools] == ["t1", "t2", "t3"]
    # 跨分类拖到另一张卡片：跟到目标卡片前面并同步分类
    assert reloaded.move_tool_to("t1", "t4", False) is True
    assert [t.id for t in reloaded.category("c2").tools] == ["t1", "t4"]
    assert reloaded.find_tool("t1")[0].id == "c2"
    assert reloaded.move_tool_to("t1", "t1", True) is False

    assert reloaded.move_category_to("c2", "c1", False) is True
    assert [c.id for c in reloaded.categories] == ["c2", "c1"]
    assert reloaded.move_category_to("c1", "c2", True) is True
    assert [c.id for c in reloaded.categories] == ["c2", "c1"]


def test_tool_path_state_and_state_store_bad_file(tmp_path: Path):
    existing = tmp_path / "a.exe"
    existing.write_text("x", encoding="utf-8")
    assert Tool(id="1", name="a", path=str(existing)).path_state == "ready"
    assert Tool(id="2", name="b", path=str(tmp_path / "missing.exe")).path_state == "missing"
    assert Tool(id="3", name="c").path_state == "unbound"

    bad_state = tmp_path / "state.json"
    bad_state.write_text("{bad", encoding="utf-8")
    store = StateStore(bad_state)
    assert store.warnings and "state.json" in store.warnings[0]
    assert store.data == {}
