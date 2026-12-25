"""场景与定时的编辑对话框：纯表单，保存成功才关闭，失败保留全部输入。"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Dict, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.models import Catalog
from core.scenes import (
    ACTION_KINDS,
    FOCUS_MINUTES,
    MAX_ACTIONS,
    MAX_DELAY_SECONDS,
    WEEKDAY_LABELS,
    Automation,
    Scene,
    SceneAction,
    SceneStore,
    SceneStoreError,
)
from .theme import Theme, glyph_icon, style_control
from .widgets import ColorPicker, IconPicker, _DialogBase

KIND_TITLES = {
    "launch_tool": "启动工具",
    "open_file": "打开文件",
    "open_folder": "打开文件夹",
    "start_focus": "开始专注",
    "notify": "桌面提醒",
}


class ActionEditor(QFrame):
    """一个动作：类型 + 目标 + 动作前等待时间。"""

    def __init__(
        self,
        action: SceneAction,
        catalog: Catalog,
        tools: Dict[str, tuple],
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self.setObjectName("actionRow")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._catalog = catalog
        self._tools = tools
        self._action_id = action.id
        self._uid = action.id

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(7)
        top = QHBoxLayout()
        top.setSpacing(7)
        self.number_label = QLabel("")
        self.number_label.setObjectName("actionNumber")
        self.number_label.setFixedWidth(45)
        top.addWidget(self.number_label)

        self.kind_combo = QComboBox()
        self.kind_combo.setObjectName("field")
        self.kind_combo.setMinimumWidth(116)
        for kind in ACTION_KINDS:
            self.kind_combo.addItem(KIND_TITLES[kind], kind)
        self.kind_combo.setCurrentIndex(max(0, self.kind_combo.findData(action.kind)))
        top.addWidget(self.kind_combo)
        top.addStretch(1)
        wait_label = QLabel("执行前等待")
        wait_label.setObjectName("inlineHint")
        top.addWidget(wait_label)
        self.delay_spin = QSpinBox()
        self.delay_spin.setObjectName("field")
        self.delay_spin.setRange(0, MAX_DELAY_SECONDS)
        self.delay_spin.setSuffix(" 秒")
        self.delay_spin.setValue(action.delay_seconds)
        self.delay_spin.setToolTip("执行到这个动作前先等待；排在第一项时从点击后开始计时")
        self.delay_spin.setFixedWidth(84)
        top.addWidget(self.delay_spin)
        self.up_button = QPushButton()
        self.up_button.setObjectName("small")
        self.up_button.setIcon(glyph_icon("up", 13))
        self.up_button.setFixedSize(32, 32)
        self.up_button.setToolTip("上移这个动作")
        self.up_button.setAccessibleName("上移动作")
        top.addWidget(self.up_button)
        self.down_button = QPushButton()
        self.down_button.setObjectName("small")
        self.down_button.setIcon(glyph_icon("down", 13))
        self.down_button.setFixedSize(32, 32)
        self.down_button.setToolTip("下移这个动作")
        self.down_button.setAccessibleName("下移动作")
        top.addWidget(self.down_button)
        self.remove_button = QPushButton()
        self.remove_button.setObjectName("smallDanger")
        self.remove_button.setIcon(glyph_icon("trash", 13))
        self.remove_button.setFixedSize(32, 32)
        self.remove_button.setToolTip("移除这个动作")
        self.remove_button.setAccessibleName("移除动作")
        top.addWidget(self.remove_button)
        outer.addLayout(top)

        self.target_host = QWidget()
        self.target_layout = QHBoxLayout(self.target_host)
        self.target_layout.setContentsMargins(52, 0, 0, 0)
        self.target_layout.setSpacing(7)
        outer.addWidget(self.target_host)
        self._targets: Dict[str, QWidget] = {}
        self._initial = action
        self._current_kind = action.kind
        self._drafts: Dict[str, SceneAction] = {action.kind: action}
        self._build_target(action.kind)
        self.kind_combo.currentIndexChanged.connect(self._on_kind_changed)

    def _clear_target(self) -> None:
        while self.target_layout.count():
            item = self.target_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self._targets.clear()

    def _draft(self) -> SceneAction:
        """从当前控件取值但不做严格校验，方便切换动作类型后恢复原内容。"""
        kind = self._current_kind
        raw: Dict[str, object] = {
            "id": self._action_id,
            "kind": kind,
            "delay_seconds": self.delay_spin.value(),
        }
        if kind == "launch_tool":
            combo = self._targets.get("tool")
            tool_id = str(combo.currentData() or "") if isinstance(combo, QComboBox) else ""
            raw["tool_id"] = tool_id
            if tool_id in self._tools:
                raw["tool_name"] = self._tools[tool_id][0]
        elif kind in ("open_file", "open_folder"):
            line = self._targets.get("path")
            raw["path"] = line.text().strip() if isinstance(line, QLineEdit) else ""
        elif kind == "start_focus":
            combo = self._targets.get("minutes")
            raw["minutes"] = combo.currentData() if isinstance(combo, QComboBox) else 25
        elif kind == "notify":
            line = self._targets.get("text")
            raw["text"] = line.text().strip() if isinstance(line, QLineEdit) else ""
        return SceneAction.from_dict(raw, strict=False)

    def _build_target(self, kind: str) -> None:
        self._clear_target()
        previous = self._drafts.get(kind, SceneAction(kind=kind))
        if kind == "launch_tool":
            combo = QComboBox()
            combo.setObjectName("field")
            selected_id = previous.tool_id if previous.kind == kind else ""
            found = False
            for tool_id, (name, category_name, ready) in self._tools.items():
                text = f"{name} · {category_name}" + ("" if ready else " · 未就绪")
                combo.addItem(text, tool_id)
                found = found or tool_id == selected_id
            if selected_id and not found:
                display = previous.tool_name or "原工具已不在工具箱"
                combo.addItem(f"{display} · 不可用", selected_id)
            if selected_id:
                combo.setCurrentIndex(max(0, combo.findData(selected_id)))
            elif combo.count():
                combo.setCurrentIndex(0)
            if not combo.count():
                combo.addItem("工具箱里还没有工具，可改用其他动作", "")
            self._targets["tool"] = combo
            self.target_layout.addWidget(combo, 1)
        elif kind in ("open_file", "open_folder"):
            line = QLineEdit()
            line.setObjectName("field")
            line.setPlaceholderText(
                "选择要打开的文件" if kind == "open_file" else "选择要打开的文件夹"
            )
            if previous.kind == kind:
                line.setText(previous.path)
            button = QPushButton("浏览…")
            button.setObjectName("small")
            button.setFixedHeight(34)
            button.clicked.connect(lambda: self._browse(kind))
            self._targets["path"] = line
            self._targets["browse"] = button
            self.target_layout.addWidget(line, 1)
            self.target_layout.addWidget(button)
        elif kind == "start_focus":
            combo = QComboBox()
            combo.setObjectName("field")
            minutes = previous.minutes if previous.kind == kind else 25
            choices = list(FOCUS_MINUTES)
            if minutes not in choices:
                choices.append(minutes)
            for value in sorted(choices):
                combo.addItem(f"{value} 分钟", value)
            combo.setCurrentIndex(max(0, combo.findData(minutes)))
            self._targets["minutes"] = combo
            self.target_layout.addWidget(combo, 1)
        elif kind == "notify":
            line = QLineEdit()
            line.setObjectName("field")
            line.setPlaceholderText("提醒内容，例如：起来喝口水，活动一下")
            line.setMaxLength(500)
            if previous.kind == kind:
                line.setText(previous.text)
            self._targets["text"] = line
            self.target_layout.addWidget(line, 1)

    def _on_kind_changed(self, _index: int) -> None:
        kind = str(self.kind_combo.currentData() or "launch_tool")
        self._drafts[self._current_kind] = self._draft()
        self._current_kind = kind
        self._build_target(kind)

    def _browse(self, kind: str) -> None:
        line = self._targets.get("path")
        if not isinstance(line, QLineEdit):
            return
        current = line.text().strip()
        start = current if current and Path(current).exists() else ""
        if kind == "open_folder":
            chosen = QFileDialog.getExistingDirectory(self, "选择要打开的文件夹", start)
        else:
            chosen = QFileDialog.getOpenFileName(
                self, "选择要打开的文件", start, "所有文件 (*.*)"
            )[0]
        if chosen:
            line.setText(chosen)

    def to_action(self) -> SceneAction:
        return SceneAction.from_dict(self._draft().to_dict(), strict=True)


class SceneEditorDialog(_DialogBase):
    def __init__(
        self,
        store: SceneStore,
        catalog: Catalog,
        scene: Optional[Scene] = None,
        parent: Optional[QWidget] = None,
    ):
        self._store = store
        self._catalog = catalog
        self._scene = scene
        self.saved_scene: Optional[Scene] = None
        super().__init__(
            "编辑场景" if scene is not None else "新建场景",
            "把平常依次要做的几件事收成一个按钮；每个动作可单独等待，失败会在报告里指出。",
            parent,
            width=650,
        )
        self._apply_extra_sheet()
        self._tools = self._collect_tools()
        self._rows: List[ActionEditor] = []

        self.name_edit = QLineEdit()
        self.name_edit.setObjectName("field")
        self.name_edit.setPlaceholderText("例如：开始写论文、晚间收心、下班前收尾")
        self.name_edit.setMaxLength(60)
        self.name_edit.setText(scene.name if scene is not None else "")
        self.add_field("场景名称", self.name_edit)

        self.desc_edit = QLineEdit()
        self.desc_edit.setObjectName("field")
        self.desc_edit.setPlaceholderText("可选：这个场景适合什么时候用")
        self.desc_edit.setMaxLength(200)
        self.desc_edit.setText(scene.description if scene is not None else "")
        self.add_field("一句话说明", self.desc_edit)

        self.icon_picker = IconPicker(
            f"glyph:{scene.icon}" if scene is not None else "glyph:layers",
            allow_program_icon=False,
            parent=self,
        )
        self.color_picker = ColorPicker(scene.color if scene is not None else "orange", parent=self)
        self.add_field("图标", self.icon_picker)
        self.add_field("主题色", self.color_picker)

        header = QHBoxLayout()
        self._list_title = QLabel("动作 · 按从上到下的顺序执行")
        self._list_title.setObjectName("fieldLabel")
        header.addWidget(self._list_title)
        header.addStretch(1)
        self.add_action_button = QPushButton("添加动作")
        self.add_action_button.setObjectName("small")
        self.add_action_button.setIcon(glyph_icon("plus", 13))
        self.add_action_button.clicked.connect(lambda: self._append_action())
        header.addWidget(self.add_action_button)
        self.root.addLayout(header)

        self.empty_actions = QLabel("还没有动作，点右上角「添加动作」开始编排。")
        self.empty_actions.setObjectName("mutedHint")
        self.empty_actions.setAlignment(Qt.AlignCenter)
        self.empty_actions.setMinimumHeight(48)
        self.root.addWidget(self.empty_actions)

        self.actions_host = QWidget()
        self.actions_layout = QVBoxLayout(self.actions_host)
        self.actions_layout.setContentsMargins(0, 0, 0, 0)
        self.actions_layout.setSpacing(8)
        self.root.addWidget(self.actions_host)
        self.root.addStretch(1)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorHint")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        self.root.addWidget(self.error_label)

        cancel = QPushButton("取消")
        cancel.setObjectName("secondary")
        cancel.clicked.connect(self.reject)
        self.save_button = QPushButton("保存场景")
        self.save_button.setObjectName("primary")
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self._on_save)
        self.footer.addStretch(1)
        self.footer.addWidget(cancel)
        self.footer.addWidget(self.save_button)

        initial_actions = [SceneAction.from_dict(a.to_dict(), strict=False) for a in scene.actions] if scene is not None else [SceneAction(kind="launch_tool")]
        if not initial_actions:
            initial_actions = [SceneAction(kind="launch_tool")]
        for action in initial_actions[:MAX_ACTIONS]:
            self._append_action(action)
        self.name_edit.setFocus()

    def _apply_extra_sheet(self) -> None:
        p = Theme.palette()
        self.setStyleSheet(
            self.styleSheet()
            + f"""
            QFrame#actionRow {{ background:{p.surface_alt}; border:1px solid {p.border}; border-radius:11px; }}
            QLabel#actionNumber {{ color:{p.accent}; font-size:11px; font-weight:700; }}
            QLabel#inlineHint, QLabel#mutedHint {{ color:{p.text_tertiary}; font-size:11px; }}
            QLabel#errorHint {{ color:{p.danger}; font-size:12px; background:{p.danger_soft}; border-radius:7px; padding:7px 9px; }}
            QSpinBox#field {{ background:{p.surface}; color:{p.text}; border:1px solid {p.border}; border-radius:7px; padding:4px 6px; min-height:23px; }}
            QSpinBox#field:focus {{ border:1px solid {p.accent}; }}
            QPushButton#small {{ padding:3px 5px; min-height:18px; }}
            """
        )

    def _collect_tools(self) -> Dict[str, tuple]:
        tools: Dict[str, tuple] = {}
        for category in self._catalog.categories:
            for tool in category.tools:
                tools[tool.id] = (tool.name, category.name, bool(tool.is_ready))
        return tools

    def _append_action(self, action: Optional[SceneAction] = None) -> None:
        if len(self._rows) >= MAX_ACTIONS:
            self._show_error(f"一个场景最多编排 {MAX_ACTIONS} 个动作")
            return
        row = ActionEditor(action or SceneAction(kind="launch_tool"), self._catalog, self._tools, self.actions_host)
        self._rows.append(row)
        row.up_button.clicked.connect(lambda: self._move_row(row, -1))
        row.down_button.clicked.connect(lambda: self._move_row(row, 1))
        row.remove_button.clicked.connect(lambda: self._remove_row(row))
        self._relayout_rows()

    def _relayout_rows(self) -> None:
        for row in self._rows:
            self.actions_layout.removeWidget(row)
        for row in self._rows:
            self.actions_layout.addWidget(row)
        total = len(self._rows)
        for index, row in enumerate(self._rows):
            row.number_label.setText(f"动作 {index + 1}")
            row.up_button.setEnabled(index > 0)
            row.down_button.setEnabled(index < total - 1)
            row.down_button.setVisible(index < total - 1)
            row.up_button.setVisible(index > 0)
        self.empty_actions.setVisible(total == 0)
        self.add_action_button.setEnabled(total < MAX_ACTIONS)
        self._list_title.setText(f"动作 · 按从上到下的顺序执行（{total}/{MAX_ACTIONS}）")
        self._hide_error()
        self._recenter_if_shown()

    def _recenter_if_shown(self) -> None:
        if not self.isVisible():
            return
        self._height_capped = False
        self._relayout(first=False)
        self.adjustSize()
        self._center_on_parent()

    def _move_row(self, row: ActionEditor, delta: int) -> None:
        try:
            index = self._rows.index(row)
        except ValueError:
            return
        target = index + delta
        if target < 0 or target >= len(self._rows):
            return
        self._rows[index], self._rows[target] = self._rows[target], self._rows[index]
        self._relayout_rows()

    def _remove_row(self, row: ActionEditor) -> None:
        if row not in self._rows:
            return
        self._rows.remove(row)
        self.actions_layout.removeWidget(row)
        row.hide()
        row.deleteLater()
        self._relayout_rows()

    def _hide_error(self) -> None:
        self.error_label.hide()
        self.error_label.setText("")

    def _show_error(self, text: str) -> None:
        self.error_label.setText(text)
        self.error_label.show()
        self._recenter_if_shown()

    def _on_save(self) -> None:
        self._hide_error()
        try:
            name = self.name_edit.text().strip()
            if not name:
                self.name_edit.setFocus()
                raise ValueError("请先填写场景名称")
            if not self._rows:
                raise ValueError("至少添加一个动作，场景才有内容可执行")
            actions = [row.to_action() for row in self._rows]
            token = self.icon_picker.value()
            icon = token[6:] if token.startswith("glyph:") else "layers"
            color = self.color_picker.value() or "orange"
            if self._scene is None:
                saved = self._store.add_scene(
                    name, self.desc_edit.text(), actions, icon=icon, color=color
                )
            else:
                saved = self._store.update_scene(
                    self._scene.id,
                    name,
                    self.desc_edit.text(),
                    actions,
                    icon=icon,
                    color=color,
                )
        except (ValueError, SceneStoreError) as exc:
            self._show_error(str(exc))
            return
        self.saved_scene = saved
        self.accept()


class AutomationEditorDialog(_DialogBase):
    def __init__(
        self,
        store: SceneStore,
        scene_id: str = "",
        automation: Optional[Automation] = None,
        parent: Optional[QWidget] = None,
    ):
        self._store = store
        self._automation = automation
        self.saved_automation: Optional[Automation] = None
        super().__init__(
            "编辑定时任务" if automation is not None else "新建定时任务",
            "到点只触发一次；错过不补、专注中跳过，执行结果会出现在「最近执行」。",
            parent,
            width=540,
        )
        p = Theme.palette()
        self.setStyleSheet(
            self.styleSheet()
            + f"QLabel#errorHint {{ color:{p.danger}; font-size:12px; background:{p.danger_soft}; border-radius:7px; padding:7px 9px; }}"
        )
        self.name_edit = QLineEdit()
        self.name_edit.setObjectName("field")
        self.name_edit.setPlaceholderText("例如：早晨开工、午间提醒")
        self.name_edit.setMaxLength(60)
        self.name_edit.setText(automation.name if automation is not None else "")
        self.add_field("任务名称", self.name_edit)

        self.scene_combo = QComboBox()
        self.scene_combo.setObjectName("field")
        for scene in store.scenes:
            self.scene_combo.addItem(scene.name, scene.id)
        wanted = automation.scene_id if automation is not None else scene_id
        self.scene_combo.setCurrentIndex(max(0, self.scene_combo.findData(wanted)))
        self.add_field("运行场景", self.scene_combo)

        self.time_edit = QLineEdit()
        self.time_edit.setObjectName("field")
        self.time_edit.setPlaceholderText("例如 08:30（24 小时制）")
        self.time_edit.setMaxLength(5)
        self.time_edit.setFixedWidth(150)
        self.time_edit.setText(automation.time_hhmm if automation is not None else "08:30")
        time_row = QHBoxLayout()
        time_row.addWidget(self.time_edit)
        local_hint = QLabel("按这台电脑的本地时间")
        local_hint.setObjectName("fieldLabel")
        time_row.addWidget(local_hint)
        time_row.addStretch(1)
        self.root.addWidget(QLabel("触发时间"))
        # add_field 的标签样式与场景对话一致
        self.root.itemAt(self.root.count() - 1).widget().setObjectName("fieldLabel")
        self.root.addLayout(time_row)

        days_label = QLabel("每周哪几天")
        days_label.setObjectName("fieldLabel")
        self.root.addWidget(days_label)
        days_row = QHBoxLayout()
        days_row.setSpacing(6)
        self.day_checks: List[QCheckBox] = []
        chosen = set(automation.weekdays) if automation is not None else set(range(5))
        for index, label in enumerate(WEEKDAY_LABELS):
            check = QCheckBox(label)
            check.setChecked(index in chosen)
            self.day_checks.append(check)
            days_row.addWidget(check)
        days_row.addStretch(1)
        self.root.addLayout(days_row)

        quick = QHBoxLayout()
        quick.setSpacing(8)
        for title, days in (("每天", range(7)), ("工作日", range(5)), ("周末", (5, 6))):
            btn = QPushButton(title)
            btn.setObjectName("small")
            btn.clicked.connect(lambda checked=False, value=tuple(days): self._set_days(value))
            quick.addWidget(btn)
        quick.addStretch(1)
        self.root.addLayout(quick)

        self.enabled_check = QCheckBox("启用这个定时任务")
        self.enabled_check.setChecked(automation.enabled if automation is not None else True)
        self.root.addSpacing(4)
        self.root.addWidget(self.enabled_check)
        self.root.addStretch(1)

        self.error_label = QLabel("")
        self.error_label.setObjectName("errorHint")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        self.root.addWidget(self.error_label)

        cancel = QPushButton("取消")
        cancel.setObjectName("secondary")
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存定时")
        save.setObjectName("primary")
        save.setDefault(True)
        save.clicked.connect(self._on_save)
        self.footer.addStretch(1)
        self.footer.addWidget(cancel)
        self.footer.addWidget(save)
        if not automation and self.scene_combo.count():
            scene_name = store.scenes[self.scene_combo.currentIndex()].name
            self.name_edit.setText(f"{scene_name} · 定时")
        self.name_edit.setFocus()
        self.name_edit.selectAll()

    def _set_days(self, days) -> None:
        for index, check in enumerate(self.day_checks):
            check.setChecked(index in days)

    def _on_save(self) -> None:
        self.error_label.hide()
        try:
            name = self.name_edit.text().strip()
            if not name:
                raise ValueError("请先填写定时任务名称")
            scene_id = str(self.scene_combo.currentData() or "")
            if not scene_id:
                raise ValueError("请选择一个要运行的场景")
            days = [index for index, check in enumerate(self.day_checks) if check.isChecked()]
            if self._automation is None:
                saved = self._store.add_automation(
                    name, scene_id, self.time_edit.text(), days, self.enabled_check.isChecked()
                )
            else:
                saved = self._store.update_automation(
                    self._automation.id,
                    name,
                    scene_id,
                    self.time_edit.text(),
                    days,
                    self.enabled_check.isChecked(),
                )
        except (ValueError, SceneStoreError) as exc:
            self.error_label.setText(str(exc))
            self.error_label.show()
            self._height_capped = False
            self._relayout(first=False)
            self.adjustSize()
            return
        self.saved_automation = saved
        self.accept()
