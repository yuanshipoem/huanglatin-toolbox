"""场景与定时：把常用操作编排成一个按钮，并把执行结果如实摊开。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.models import Catalog
from core import autostart
from core.scenes import Automation, Scene, SceneStore, SceneStoreError, next_run_text

from .scene_dialogs import AutomationEditorDialog, SceneEditorDialog
from .scene_executor import ACTION_LABELS, action_summary
from .scene_motion import (
    RunProgressBar,
    RunningPulseDriver,
    SceneCard,
    motion_enabled,
    play_reveal,
    settle_reveal,
)
from .theme import Theme, glyph_icon, themed_tint


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        child = item.layout()
        if widget is not None:
            widget.hide()
            widget.deleteLater()
        elif child is not None:
            _clear_layout(child)


class ScenesPage(QWidget):
    runRequested = Signal(str, str)
    stopRequested = Signal()
    notice = Signal(str, bool)

    def __init__(self, store: SceneStore, catalog: Catalog, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("scenesPage")
        self.store = store
        self.catalog = catalog
        self.reports: List[Dict[str, Any]] = []
        self._selected_report: Optional[Dict[str, Any]] = None
        self._live_report: Optional[Dict[str, Any]] = None
        self.report_picker: Optional[QComboBox] = None
        self._scene_cards: List[SceneCard] = []
        self._auto_cards: List[QFrame] = []
        self._report_card_widget: Optional[QFrame] = None
        self._report_rows: List[QWidget] = []
        self._progress_meter: Optional[RunProgressBar] = None
        self._rendered_report: Optional[Dict[str, Any]] = None
        self._rendered_step_count = 0
        self._intro_timer = QTimer(self)
        self._intro_timer.setSingleShot(True)
        self._intro_timer.timeout.connect(self._play_intro)
        self._pulse_driver = RunningPulseDriver(self)
        self._pulse_driver.connect_tick(self._on_pulse_tick)
        self._apply_style()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("scenesScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.body.setObjectName("scenesBody")
        self.scroll.setWidget(self.body)
        outer.addWidget(self.scroll)

        self.content = QVBoxLayout(self.body)
        self.content.setContentsMargins(0, 0, 10, 12)
        self.content.setSpacing(8)

        scene_header, self.new_scene_button = self._section_header(
            "手动场景",
            "一次点击，按顺序做完几件事；等待不会挡住窗口。",
            "新建场景",
            self._new_scene,
        )
        self.content.addWidget(scene_header)
        self.scene_host = QWidget()
        self.scene_layout = QVBoxLayout(self.scene_host)
        self.scene_layout.setContentsMargins(0, 0, 0, 0)
        self.scene_layout.setSpacing(8)
        self.content.addWidget(self.scene_host)
        self.content.addSpacing(8)

        auto_header, self.new_automation_button = self._section_header(
            "定时任务",
            "按本地时间运行；到点只触发一次，错过不补，专注中跳过。",
            "新建定时",
            self._new_automation,
        )
        self.content.addWidget(auto_header)
        self.auto_host = QWidget()
        self.auto_layout = QVBoxLayout(self.auto_host)
        self.auto_layout.setContentsMargins(0, 0, 0, 0)
        self.auto_layout.setSpacing(8)
        self.content.addWidget(self.auto_host)
        self.startup_label = QLabel("")
        self.startup_label.setObjectName("scheduleNotice")
        self.startup_label.setWordWrap(True)
        self.startup_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.content.addWidget(self.startup_label)
        self.content.addSpacing(8)

        report_title = QLabel("最近执行")
        report_title.setObjectName("sectionTitle")
        self.content.addWidget(report_title)
        self.report_host = QWidget()
        self.report_layout = QVBoxLayout(self.report_host)
        self.report_layout.setContentsMargins(0, 0, 0, 0)
        self.report_layout.setSpacing(8)
        self.content.addWidget(self.report_host)
        self.content.addStretch(1)

        self.refresh_data()

    # ---- 动效生命周期 ----

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._resume_motion()
        if not self._intro_timer.isActive():
            self._intro_timer.start(0)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._intro_timer.stop()
        self._pulse_driver.set_active(False)
        self._settle_motion()
        super().hideEvent(event)

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._sync_motion_driver()

    def _play_intro(self) -> None:
        if not motion_enabled(self):
            return
        order: List[QWidget] = [*self._scene_cards, *self._auto_cards]
        for index, widget in enumerate(order):
            play_reveal(
                widget,
                delay_ms=min(index * 36, 216),
                duration_ms=280,
                travel_px=8,
            )
        if self._report_card_widget is not None:
            play_reveal(
                self._report_card_widget,
                delay_ms=min(len(order) * 28, 210) + (20 if order else 0),
                duration_ms=280,
                travel_px=8,
            )

    def _resume_motion(self) -> None:
        for card in self._scene_cards:
            if card.running:
                card.set_running(True, animated=motion_enabled(card))
        self._sync_motion_driver()

    def _settle_motion(self) -> None:
        for widget in [*self._scene_cards, *self._auto_cards, self._report_card_widget]:
            settle_reveal(widget)
        for row in self._report_rows:
            settle_reveal(row)
        if self._progress_meter is not None:
            self._progress_meter.finish_motion()

    def _sync_motion_driver(self) -> None:
        breathing_card = any(card.motion_active for card in self._scene_cards)
        breathing_meter = self._progress_meter is not None and self._progress_meter.is_running
        self._pulse_driver.set_active(motion_enabled(self) and (breathing_card or breathing_meter))

    def _on_pulse_tick(self, pulse: float, phase: float) -> None:
        for card in self._scene_cards:
            if card.motion_active:
                card.set_pulse(pulse)
        if self._progress_meter is not None and self._progress_meter.is_running:
            self._progress_meter.set_phase(phase)

    # ---- 外观 ----

    def _section_header(
        self, title: str, hint: str, button_text: str, handler: Callable[[], None]
    ):
        holder = QWidget()
        box = QVBoxLayout(holder)
        box.setContentsMargins(0, 0, 0, 2)
        box.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(8)
        label = QLabel(title)
        label.setObjectName("sectionTitle")
        top.addWidget(label)
        top.addStretch(1)
        button = QPushButton(button_text)
        button.setObjectName("scenesSecondary")
        button.setIcon(glyph_icon("plus", 14, Theme.palette().text))
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda checked=False: handler())
        top.addWidget(button)
        box.addLayout(top)
        caption = QLabel(hint)
        caption.setObjectName("sectionHint")
        caption.setWordWrap(True)
        box.addWidget(caption)
        return holder, button

    def _apply_style(self) -> None:
        p = Theme.palette()
        px = Theme.px
        dark = Theme.mode() == "dark"
        good = "#6FD0A3" if dark else "#2D855E"
        self.setStyleSheet(
            f"""
            QWidget#scenesPage {{ background:transparent; }}
            QScrollArea#scenesScroll {{ background:transparent; border:none; }}
            QWidget#scenesBody {{ background:transparent; }}
            QLabel#sectionTitle {{ color:{p.text}; font-size:{px(16)}px; font-weight:700; }}
            QLabel#sectionHint {{ color:{p.text_tertiary}; font-size:{px(11)}px; }}
            QLabel#scheduleNotice {{
                color:{p.text_secondary}; background:{p.surface_alt}; border:1px solid {p.border};
                border-radius:8px; padding:7px 10px; font-size:{px(11)}px;
            }}
            QFrame#sceneCard, QFrame#automationCard, QFrame#reportCard {{
                background:{p.surface}; border:1px solid {p.border}; border-radius:13px;
            }}
            QFrame#emptyPanel {{
                background:{p.surface}; border:1px dashed {p.border}; border-radius:13px;
            }}
            QFrame#emptyInline {{ background:{p.surface_alt}; border:none; border-radius:10px; }}
            QLabel#tileBadge {{
                background:{p.accent_soft}; color:{p.accent_on_soft or p.accent}; border-radius:10px;
            }}
            QLabel#sceneName {{ color:{p.text}; font-size:{px(14)}px; font-weight:700; }}
            QLabel#sceneDesc {{ color:{p.text_secondary}; font-size:{px(11.5)}px; }}
            QLabel#sceneSteps {{ color:{p.text_secondary}; font-size:{px(11.5)}px; }}
            QLabel#scheduleText {{ color:{p.text}; font-size:{px(13)}px; font-weight:600; }}
            QLabel#mutedText {{ color:{p.text_tertiary}; font-size:{px(11)}px; }}
            QLabel#emptyTitle {{ color:{p.text}; font-size:{px(14)}px; font-weight:600; }}
            QLabel#emptyHint {{ color:{p.text_secondary}; font-size:{px(11.5)}px; }}
            QPushButton#scenesPrimary {{
                background:{p.accent}; color:{p.accent_text}; border:none; border-radius:8px;
                padding:7px 15px; font-weight:600; min-height:18px; max-height:18px;
            }}
            QPushButton#scenesPrimary:hover {{ background:{p.primary_hover}; }}
            QPushButton#scenesPrimary:pressed {{ background:{p.primary_pressed}; }}
            QPushButton#scenesPrimary:disabled {{ background:{p.surface_alt}; color:{p.text_tertiary}; }}
            QPushButton#scenesSecondary {{
                background:{p.surface}; color:{p.text}; border:1px solid {p.border}; border-radius:8px;
                padding:6px 11px; min-height:18px; max-height:18px;
            }}
            QPushButton#scenesSecondary:hover {{ border-color:{p.accent}; color:{p.accent}; }}
            QPushButton#scenesSecondary:disabled {{ color:{p.text_tertiary}; border-color:{p.border}; }}
            QPushButton#scenesDanger {{
                background:{p.surface}; color:{p.danger}; border:1px solid {p.danger}; border-radius:8px;
                padding:6px 11px; min-height:18px; max-height:18px;
            }}
            QPushButton#scenesDanger:hover {{ background:{p.danger_soft}; }}
            QPushButton#scenesIcon {{ background:transparent; border:none; border-radius:7px; padding:4px; }}
            QPushButton#scenesIcon:hover {{ background:{p.surface_hover}; }}
            QPushButton#scenesIcon:disabled {{ background:transparent; }}
            QPushButton#toggleOn, QPushButton#toggleOff {{
                border-radius:12px; padding:4px 12px; font-size:{px(11)}px; font-weight:600; min-height:17px; max-height:17px;
            }}
            QPushButton#toggleOn {{ background:{p.accent_soft}; color:{p.accent_on_soft or p.accent}; border:1px solid {p.accent}; }}
            QPushButton#toggleOff {{ background:{p.surface_alt}; color:{p.text_tertiary}; border:1px solid {p.border}; }}
            QComboBox#scenesCombo {{
                background:{p.surface}; color:{p.text}; border:1px solid {p.border};
                border-radius:8px; padding:5px 10px; min-height:22px;
            }}
            QComboBox#scenesCombo:focus {{ border:1px solid {p.accent}; }}
            QComboBox#scenesCombo QAbstractItemView {{
                background:{p.surface}; color:{p.text}; border:1px solid {p.border};
                selection-background-color:{p.accent_soft}; selection-color:{p.text};
            }}
            QLabel#liveBadge {{ color:{p.accent}; font-size:{px(12)}px; font-weight:700; }}
            QLabel#successBadge {{ color:{good}; font-size:{px(12)}px; font-weight:700; }}
            QLabel#failureBadge {{ color:{p.danger}; font-size:{px(12)}px; font-weight:700; }}
            QLabel#warningBadge {{ color:{p.accent}; font-size:{px(12)}px; font-weight:700; }}
            QLabel#okMark {{ color:{good}; font-size:{px(13)}px; font-weight:700; }}
            QLabel#failMark {{ color:{p.danger}; font-size:{px(13)}px; font-weight:700; }}
            QLabel#reportItemTitle {{ color:{p.text}; font-size:{px(12)}px; font-weight:600; }}
            QLabel#reportMessage {{ color:{p.text_secondary}; font-size:{px(11)}px; }}
            """
        )

    def refresh_theme(self) -> None:
        self._apply_style()
        icon_color = Theme.palette().text
        self.new_scene_button.setIcon(glyph_icon("plus", 14, icon_color))
        self.new_automation_button.setIcon(glyph_icon("plus", 14, icon_color))
        self.refresh_data()

    def refresh_data(self) -> None:
        self._render_scenes()
        self._render_automations()
        self._render_report()
        self._refresh_startup_notice()

    def _refresh_startup_notice(self) -> None:
        try:
            state = autostart.read_state()
            detail = autostart.status_text(state)
            running_at_boot = bool(state.get("registered")) and state.get("approved") is not False
        except Exception:
            detail = "暂时无法读取开机自启状态，请在「设置 · 启动应用」里确认"
            running_at_boot = False
        if running_at_boot:
            text = (
                "定时任务只在工具箱运行时触发；彻底退出、关机或电脑睡眠时会错过且不补跑。"
                f"开机自启：{detail}。"
            )
        else:
            text = (
                "定时任务只在工具箱运行时触发；当前开机自启未开启，重启电脑后需要手动打开工具箱，"
                f"错过的定时不会补跑。（{detail}）"
            )
        protected = str(getattr(self.store, "read_only_reason", "") or "").strip()
        if protected:
            text = (
                f"场景文件已进入只读保护：{protected}。"
                "现在不会覆盖原文件，新建、编辑、启停和执行记录都暂不能保存；"
                "请先备份或修复该文件，再重启工具箱。\n"
                + text
            )
        self.startup_label.setText(text)

    # ---- 手动场景 ----

    def _small_icon_button(self, glyph: str, label: str, handler: Callable[[], None], enabled: bool = True) -> QPushButton:
        button = QPushButton()
        button.setObjectName("scenesIcon")
        button.setIcon(glyph_icon(glyph, 16, Theme.palette().text_secondary))
        button.setFixedSize(30, 30)
        button.setToolTip(label)
        button.setAccessibleName(label)
        button.setEnabled(enabled)
        if enabled:
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda checked=False: handler())
        return button

    def _render_scenes(self) -> None:
        _clear_layout(self.scene_layout)
        self._scene_cards = []
        scenes = self.store.scenes
        busy = self._live_report is not None
        if not scenes:
            empty = QFrame()
            empty.setObjectName("emptyPanel")
            box = QVBoxLayout(empty)
            box.setContentsMargins(18, 16, 18, 16)
            box.setSpacing(5)
            title = QLabel("把一个常用流程收成一个按钮")
            title.setObjectName("emptyTitle")
            hint = QLabel("例如：启动工具 → 等待 5 秒 → 开始专注。失败时仍会继续后面的步骤，并在报告里说明原因。")
            hint.setObjectName("emptyHint")
            hint.setWordWrap(True)
            create = QPushButton("新建第一个场景")
            create.setObjectName("scenesPrimary")
            create.setIcon(glyph_icon("plus", 15))
            create.setCursor(Qt.PointingHandCursor)
            create.clicked.connect(lambda checked=False: self._new_scene())
            row = QHBoxLayout()
            row.addWidget(create)
            row.addStretch(1)
            box.addWidget(title)
            box.addWidget(hint)
            box.addSpacing(5)
            box.addLayout(row)
            self.scene_layout.addWidget(empty)
            self._sync_motion_driver()
            return

        total = len(scenes)
        live = self._live_report
        for index, scene in enumerate(scenes):
            card = SceneCard()
            card.setObjectName("sceneCard")
            card.setToolTip(
                "正在执行，等本次结束再试"
                if busy
                else "双击立即执行；也可以点右侧「立即执行」"
            )
            card.doubleClicked.connect(
                lambda sid=scene.id: self._request_manual_run(sid)
            )
            layout = QHBoxLayout(card)
            layout.setContentsMargins(14, 11, 12, 11)
            layout.setSpacing(11)
            tile = QLabel()
            tile.setObjectName("tileBadge")
            tile.setFixedSize(40, 40)
            tile.setAlignment(Qt.AlignCenter)
            tint, soft, _on_tint = themed_tint(scene.color)
            tile.setStyleSheet(f"background:{soft}; border-radius:12px;")
            tile.setPixmap(glyph_icon(scene.icon, 21, tint).pixmap(21, 21))
            layout.addWidget(tile, 0, Qt.AlignTop)

            middle = QVBoxLayout()
            middle.setSpacing(3)
            name = QLabel(scene.name)
            name.setObjectName("sceneName")
            name.setWordWrap(True)
            middle.addWidget(name)
            if scene.description:
                desc = QLabel(scene.description)
                desc.setObjectName("sceneDesc")
                desc.setWordWrap(True)
                middle.addWidget(desc)
            steps = QLabel(
                "\n".join(f"{i + 1}. {action_summary(action)}" for i, action in enumerate(scene.actions))
            )
            steps.setObjectName("sceneSteps")
            steps.setWordWrap(True)
            steps.setTextInteractionFlags(Qt.TextSelectableByMouse)
            middle.addWidget(steps)
            layout.addLayout(middle, 1)

            side = QVBoxLayout()
            side.setSpacing(7)
            icons = QHBoxLayout()
            icons.setSpacing(2)
            icons.addStretch(1)
            icons.addWidget(self._small_icon_button("up", "上移场景", lambda sid=scene.id: self._move_scene(sid, -1), index > 0))
            icons.addWidget(self._small_icon_button("down", "下移场景", lambda sid=scene.id: self._move_scene(sid, 1), index < total - 1))
            copy_button = QPushButton("复制")
            copy_button.setObjectName("scenesSecondary")
            copy_button.setFixedHeight(29)
            copy_button.setToolTip("复制这个场景的动作，新建一份独立副本")
            copy_button.setAccessibleName("复制场景")
            copy_button.setCursor(Qt.PointingHandCursor)
            copy_button.clicked.connect(lambda checked=False, sid=scene.id: self._duplicate_scene(sid))
            icons.addWidget(copy_button)
            icons.addWidget(self._small_icon_button("edit", "编辑场景", lambda sid=scene.id: self._edit_scene(sid)))
            icons.addWidget(self._small_icon_button("trash", "删除场景", lambda sid=scene.id: self._delete_scene(sid)))
            side.addLayout(icons)
            side.addStretch(1)
            run = QPushButton("执行中…" if busy else "立即执行")
            run.setObjectName("scenesPrimary")
            run.setEnabled(not busy)
            run.setToolTip("正在执行另一个场景，等它结束后再试" if busy else "按顺序执行这个场景，不打断当前工作")
            if not busy:
                run.setIcon(glyph_icon("launch", 15, Theme.palette().accent_text))
                run.setCursor(Qt.PointingHandCursor)
                run.clicked.connect(lambda checked=False, sid=scene.id: self._request_manual_run(sid))
            side.addWidget(run)
            layout.addLayout(side)
            self.scene_layout.addWidget(card)
            self._scene_cards.append(card)
            active = live is not None and live.get("scene_id") == scene.id
            card.setProperty("running", active)
            card.set_running(active, animated=motion_enabled(card))
        self._sync_motion_driver()

    def _new_scene(self) -> None:
        if self._live_report is not None:
            self.notice.emit("场景正在执行，请等它结束后再改场景。", False)
            return
        dialog = SceneEditorDialog(self.store, self.catalog, None, self)
        if dialog.exec() == dialog.DialogCode.Accepted and dialog.saved_scene is not None:
            self._render_scenes()
            self._render_automations()
            self.notice.emit(f"场景「{dialog.saved_scene.name}」已保存", True)

    def _request_manual_run(self, scene_id: str) -> None:
        if self._live_report is not None:
            self.notice.emit("另一个场景仍在执行，请等它结束再试。", False)
            return
        self.runRequested.emit(scene_id, "手动执行")

    def _duplicate_scene(self, scene_id: str) -> None:
        if self._live_report is not None:
            self.notice.emit("场景正在执行，请等它结束后再复制。", False)
            return
        try:
            clone = self.store.duplicate_scene(scene_id)
        except (ValueError, SceneStoreError) as exc:
            self.notice.emit(str(exc), False)
            return
        self.refresh_data()
        self.notice.emit(f"已复制为「{clone.name}」，可继续编辑它的动作和图标。", True)

    def _edit_scene(self, scene_id: str) -> None:
        if self._live_report is not None:
            self.notice.emit("场景正在执行，请等它结束后再改场景。", False)
            return
        scene = self.store.scene(scene_id)
        if scene is None:
            self.refresh_data()
            return
        dialog = SceneEditorDialog(self.store, self.catalog, scene, self)
        if dialog.exec() == dialog.DialogCode.Accepted and dialog.saved_scene is not None:
            self._render_scenes()
            self._render_automations()
            self.notice.emit(f"场景「{dialog.saved_scene.name}」已更新", True)

    def _move_scene(self, scene_id: str, offset: int) -> None:
        if self._live_report is not None:
            self.notice.emit("场景正在执行，请等它结束后再改顺序。", False)
            return
        if not self.store.move_scene(scene_id, offset):
            self.notice.emit("保存场景顺序失败，原文件未被覆盖。请检查磁盘空间或文件权限。", False)
            return
        self._render_scenes()

    def _delete_scene(self, scene_id: str) -> None:
        if self._live_report is not None:
            self.notice.emit("场景正在执行，请等它结束后再删除。", False)
            return
        scene = self.store.scene(scene_id)
        if scene is None:
            self.refresh_data()
            return
        linked = len(self.store.automations_for(scene_id))
        detail = f"\n它的 {linked} 个定时任务也会一起删除。" if linked else ""
        if not self._ask("删除场景", f"确定删除「{scene.name}」吗？{detail}\n这一步无法撤回。", "删除"):
            return
        try:
            removed, _count = self.store.delete_scene(scene_id)
        except SceneStoreError as exc:
            self.notice.emit(str(exc), False)
            return
        if removed:
            self.refresh_data()
            self.notice.emit(
                f"已删除场景「{scene.name}」" + (f"及 {linked} 个定时任务" if linked else ""), True
            )
        else:
            self.refresh_data()

    # ---- 定时任务 ----

    def _render_automations(self) -> None:
        _clear_layout(self.auto_layout)
        self._auto_cards = []
        automations = self.store.automations
        has_scenes = bool(self.store.scenes)
        self.new_automation_button.setEnabled(has_scenes and len(automations) < 200)
        self.new_automation_button.setToolTip("" if has_scenes else "先新建一个场景，定时任务才有内容可运行")
        if not automations:
            empty = QFrame()
            empty.setObjectName("emptyInline")
            row = QHBoxLayout(empty)
            row.setContentsMargins(13, 10, 13, 10)
            hint = QLabel(
                "还没有定时任务。先编排一个场景，再让它按时间自动运行。"
                if has_scenes
                else "还没有场景。新建场景后，可以把它安排在指定时间自动运行。"
            )
            hint.setObjectName("mutedText")
            hint.setWordWrap(True)
            row.addWidget(hint)
            self.auto_layout.addWidget(empty)
            return

        for item in automations:
            card = self._automation_card(item)
            self.auto_layout.addWidget(card)
            self._auto_cards.append(card)

    def _automation_card(self, item: Automation) -> QFrame:
        card = QFrame()
        card.setObjectName("automationCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        layout = QHBoxLayout(card)
        layout.setContentsMargins(14, 10, 12, 10)
        layout.setSpacing(11)
        tile = QLabel()
        tile.setObjectName("tileBadge")
        tile.setFixedSize(38, 38)
        tile.setAlignment(Qt.AlignCenter)
        tile.setPixmap(glyph_icon("clock", 20, Theme.palette().accent_on_soft or Theme.palette().accent).pixmap(20, 20))
        layout.addWidget(tile, 0, Qt.AlignTop)

        middle = QVBoxLayout()
        middle.setSpacing(3)
        name = QLabel(item.name)
        name.setObjectName("sceneName")
        name.setWordWrap(True)
        middle.addWidget(name)
        scene = self.store.scene(item.scene_id)
        scene_name = scene.name if scene is not None else "场景已不存在"
        schedule = QLabel(f"{item.schedule_text}  ·  运行「{scene_name}」")
        schedule.setObjectName("scheduleText")
        schedule.setWordWrap(True)
        middle.addWidget(schedule)
        next_label = QLabel(f"下次触发：{next_run_text(item)}")
        next_label.setObjectName("scheduleText")
        next_label.setWordWrap(True)
        middle.addWidget(next_label)
        result_names = {
            "success": "上次成功",
            "partial": "上次部分完成",
            "failed": "上次失败",
            "skipped": "上次已跳过",
            "missed": "上次已错过",
        }
        if item.last_status:
            stamp = item.last_result_at[5:] if len(item.last_result_at) >= 16 else item.last_result_at
            result_text = f"{result_names.get(item.last_status, '上次结果')} {stamp}：{item.last_message or '无补充说明'}"
        else:
            result_text = "还没有定时执行记录；错过不补、专注中跳过、运行中不重入。"
        meta = QLabel(result_text)
        meta.setObjectName("mutedText")
        meta.setWordWrap(True)
        middle.addWidget(meta)
        layout.addLayout(middle, 1)

        side = QVBoxLayout()
        side.setSpacing(5)
        toggle = QPushButton("已启用" if item.enabled else "已暂停")
        toggle.setObjectName("toggleOn" if item.enabled else "toggleOff")
        toggle.setCheckable(True)
        toggle.setChecked(item.enabled)
        toggle.setToolTip("点一下暂停或重新启用这个定时任务")
        toggle.setAccessibleName(f"{item.name}：{'已启用' if item.enabled else '已暂停'}")
        toggle.setCursor(Qt.PointingHandCursor)
        toggle.clicked.connect(lambda checked, aid=item.id: self._toggle_automation(aid, checked))
        side.addWidget(toggle)
        buttons = QHBoxLayout()
        buttons.setSpacing(2)
        buttons.addStretch(1)
        buttons.addWidget(self._small_icon_button("edit", "编辑定时任务", lambda aid=item.id: self._edit_automation(aid)))
        buttons.addWidget(self._small_icon_button("trash", "删除定时任务", lambda aid=item.id: self._delete_automation(aid)))
        side.addLayout(buttons)
        layout.addLayout(side)
        return card

    def _new_automation(self) -> None:
        if not self.store.scenes:
            self.notice.emit("请先新建一个场景，再为它设置运行时间。", False)
            return
        dialog = AutomationEditorDialog(self.store, parent=self)
        if dialog.exec() == dialog.DialogCode.Accepted and dialog.saved_automation is not None:
            self._render_automations()
            self.notice.emit(f"定时任务「{dialog.saved_automation.name}」已保存", True)

    def _edit_automation(self, automation_id: str) -> None:
        item = self.store.automation(automation_id)
        if item is None:
            self.refresh_data()
            return
        dialog = AutomationEditorDialog(self.store, automation=item, parent=self)
        if dialog.exec() == dialog.DialogCode.Accepted and dialog.saved_automation is not None:
            self._render_automations()
            self.notice.emit(f"定时任务「{dialog.saved_automation.name}」已更新", True)

    def _toggle_automation(self, automation_id: str, enabled: bool) -> None:
        if not self.store.set_automation_enabled(automation_id, enabled):
            self.notice.emit("保存定时任务状态失败，原文件未被覆盖。", False)
        self._render_automations()

    def _delete_automation(self, automation_id: str) -> None:
        item = self.store.automation(automation_id)
        if item is None:
            self._render_automations()
            return
        if not self._ask("删除定时任务", f"确定删除定时任务「{item.name}」吗？\n关联的场景会保留。", "删除"):
            return
        self._delete_automation_confirmed(automation_id, item.name)

    def _delete_automation_confirmed(self, automation_id: str, name: str) -> None:
        if self.store.delete_automation(automation_id):
            self._render_automations()
            self.notice.emit(f"定时任务「{name}」已删除", True)
        else:
            self._render_automations()
            self.notice.emit("删除定时任务失败，原文件未被覆盖。", False)

    # ---- 报告 ----

    def on_scheduled_skip(
        self,
        item: Automation,
        scene: Scene,
        status: str,
        reason: str,
        when: datetime,
    ) -> None:
        """定时到点却未执行时也留下记录；不伪装成一次运行，更不补启动。"""
        report = {
            "scene_id": scene.id,
            "scene_name": scene.name,
            "automation_id": item.id,
            "automation_name": item.name,
            "origin": f"定时 · {item.name}",
            "started_at": when.isoformat(timespec="minutes"),
            "started_clock": when.strftime("%H:%M"),
            "finished_at": when.isoformat(timespec="minutes"),
            "finished_clock": when.strftime("%H:%M"),
            "elapsed_ms": 0,
            "ok": False,
            "total": 0,
            "succeeded": 0,
            "failed": 0,
            "remaining": 0,
            "cancelled": False,
            "skipped": True,
            "status": status,
            "reason": reason,
            "items": [],
        }
        self.reports.insert(0, report)
        del self.reports[30:]
        self._selected_report = report
        self._render_automations()
        self._render_report()

    def on_run_started(self, report: Dict[str, Any]) -> None:
        self._live_report = report
        self._selected_report = report
        self.reports.insert(0, report)
        del self.reports[30:]
        self._render_scenes()
        self._render_report()

    def on_run_step(self, report: Dict[str, Any], _item: Dict[str, Any]) -> None:
        self._render_report()

    def on_run_finished(self, report: Dict[str, Any]) -> None:
        if self._live_report is report:
            self._live_report = None
        self._render_scenes()
        self._render_automations()
        self._render_report()

    def _render_report(self) -> None:
        selected = self._selected_report if self._selected_report in self.reports else None
        if selected is None and self.reports:
            selected = self.reports[0]
        same_report = selected is not None and self._rendered_report is selected
        progress_start: Optional[float] = None
        prior_steps: Optional[int] = None
        if same_report:
            if self._progress_meter is not None:
                progress_start = self._progress_meter.ratio
            prior_steps = self._rendered_step_count
        _clear_layout(self.report_layout)
        self.report_picker = None
        self._report_card_widget = None
        self._report_rows = []
        self._progress_meter = None
        self._rendered_report = None
        self._rendered_step_count = 0
        if not self.reports:
            empty = QFrame()
            empty.setObjectName("emptyInline")
            box = QHBoxLayout(empty)
            box.setContentsMargins(13, 10, 13, 10)
            hint = QLabel("还没有执行记录。点上面的「立即执行」，每一步的结果都会留在这里。")
            hint.setObjectName("mutedText")
            hint.setWordWrap(True)
            box.addWidget(hint)
            self.report_layout.addWidget(empty)
            self._sync_motion_driver()
            return

        if selected is None:
            selected = self.reports[0]
        self._selected_report = selected
        if len(self.reports) > 1:
            top = QHBoxLayout()
            top.setSpacing(8)
            hint = QLabel(f"本次会话共 {len(self.reports)} 次记录")
            hint.setObjectName("mutedText")
            top.addWidget(hint)
            top.addStretch(1)
            picker = QComboBox()
            picker.setObjectName("scenesCombo")
            picker.setMaximumWidth(340)
            for report_index, report in enumerate(self.reports):
                suffix = "执行中…" if report is self._live_report else report.get("started_clock", "")
                picker.addItem(
                    f"{report.get('origin', '手动执行')} · {report.get('scene_name', '')} · {suffix}",
                    report_index,
                )
            picker.setCurrentIndex(max(0, self.reports.index(selected)))
            picker.currentIndexChanged.connect(
                lambda index, p=picker: self._select_report_index(p.currentIndex())
            )
            picker.setAccessibleName("选择要查看的执行报告")
            top.addWidget(picker)
            wrapper = QWidget()
            wrapper.setLayout(top)
            self.report_layout.addWidget(wrapper)
            self.report_picker = picker

        card, meter, rows, new_rows = self._report_card(
            selected,
            progress_start=progress_start if same_report else None,
            prior_steps=prior_steps if same_report else None,
            # 最小化或页面尚未显示时不从零启动隐藏的进度动画；恢复可见后再按下一份报告继续。
            animate=(
                motion_enabled(self)
                and self.isVisible()
                and not self.window().isMinimized()
            ),
        )
        self.report_layout.addWidget(card)
        self._report_card_widget = card
        self._progress_meter = meter
        self._report_rows = rows
        self._rendered_report = selected
        self._rendered_step_count = len(list(selected.get("items", [])))
        running = self._live_report is selected
        if running and motion_enabled(card):
            for index, row_widget in enumerate(new_rows):
                play_reveal(
                    row_widget,
                    delay_ms=min(index * 45, 135),
                    duration_ms=260,
                    travel_px=4,
                    collapse=True,
                )
        self._sync_motion_driver()

    def _select_report(self, report: Optional[Dict[str, Any]]) -> None:
        if report is None:
            return
        self._selected_report = report
        self._render_report()

    def _select_report_index(self, index: int) -> None:
        # QComboBox 的 itemData 经 Qt 拷贝会断开正在执行报告的引用身份，
        # 因此只存列表下标并回到 reports 里的原始对象。
        if isinstance(index, int) and 0 <= index < len(self.reports):
            self._select_report(self.reports[index])

    def _report_card(
        self,
        report: Dict[str, Any],
        *,
        progress_start: Optional[float] = None,
        prior_steps: Optional[int] = None,
        animate: bool = False,
    ) -> tuple[QFrame, Optional[RunProgressBar], List[QWidget], List[QWidget]]:
        p = Theme.palette()
        dark = Theme.mode() == "dark"
        good = "#6FD0A3" if dark else "#2D855E"
        card = QFrame()
        card.setObjectName("reportCard")
        card.setAttribute(Qt.WA_StyledBackground, True)
        outer = QVBoxLayout(card)
        outer.setContentsMargins(16, 13, 15, 13)
        outer.setSpacing(8)

        running = self._live_report is report
        skipped = bool(report.get("skipped"))
        items = list(report.get("items", []))
        total = int(report.get("total", 0))
        failed = int(report.get("failed", 0))
        succeeded = int(report.get("succeeded", 0))
        cancelled = bool(report.get("cancelled"))
        top = QHBoxLayout()
        top.setSpacing(8)
        if skipped:
            status = str(report.get("status") or "skipped")
            if status == "missed":
                status_text, tone = "已错过 · 本次未补跑", "warningBadge"
            elif status == "skipped":
                status_text, tone = "已跳过 · 本次未执行", "warningBadge"
            else:
                status_text, tone = "未能执行", "failureBadge"
        elif running:
            status_text, tone = f"执行中 · 已完成 {len(items)} / {total} 步", "liveBadge"
        elif cancelled:
            status_text, tone = f"已中止 · 完成 {succeeded} / {total} 步，未执行 {int(report.get('remaining', 0))} 步", "failureBadge"
        elif failed:
            status_text, tone = f"已完成，但有 {failed} 项失败", "failureBadge"
        else:
            status_text, tone = f"全部完成 · {succeeded} / {total} 步", "successBadge"
        badge = QLabel(status_text)
        badge.setObjectName(tone)
        top.addWidget(badge)
        title = QLabel(f"{report.get('scene_name', '场景')} · {report.get('origin', '手动执行')} · {report.get('started_clock', '')}")
        title.setObjectName("mutedText")
        title.setWordWrap(True)
        top.addWidget(title, 1)
        if running:
            stop = QPushButton("停止后续")
            stop.setObjectName("scenesDanger")
            stop.setToolTip("立即中止，尚未执行的步骤不会继续")
            stop.setCursor(Qt.PointingHandCursor)
            stop.clicked.connect(lambda checked=False: self.stopRequested.emit())
            top.addWidget(stop)
        outer.addLayout(top)

        meter: Optional[RunProgressBar] = None
        completed = max(0, succeeded + failed)
        if not skipped and total > 0:
            ratio = min(1.0, completed / total)
            if running:
                progress_color = p.accent
            elif cancelled or failed:
                progress_color = p.danger
            else:
                progress_color = good
            meter = RunProgressBar(
                QColor(progress_color),
                ratio,
                start=progress_start,
                running=running,
                animate=bool(animate),
            )
            outer.addWidget(meter)

        row_widgets: List[QWidget] = []
        new_row_widgets: List[QWidget] = []
        seen_before = (prior_steps or 0) if running else 0
        if skipped:
            reason = QLabel(str(report.get("reason") or "这次定时没有执行任何动作。"))
            reason.setObjectName("reportMessage")
            reason.setWordWrap(True)
            outer.addWidget(reason)
        elif items:
            for index, item in enumerate(items):
                row_widget = QWidget()
                row_widget.setObjectName("reportRow")
                row = QHBoxLayout(row_widget)
                row.setContentsMargins(0, 0, 0, 0)
                row.setSpacing(7)
                ok = bool(item.get("ok"))
                mark = QLabel("✓" if ok else "×")
                mark.setObjectName("okMark" if ok else "failMark")
                mark.setFixedWidth(14)
                mark.setAlignment(Qt.AlignTop)
                row.addWidget(mark)
                text_box = QVBoxLayout()
                text_box.setSpacing(1)
                label = QLabel(f"{item.get('label', '动作')} · {item.get('target', '')}")
                label.setObjectName("reportItemTitle")
                label.setWordWrap(True)
                message = QLabel(str(item.get("message", "")))
                message.setObjectName("reportMessage")
                message.setWordWrap(True)
                text_box.addWidget(label)
                if item.get("message"):
                    text_box.addWidget(message)
                row.addLayout(text_box, 1)
                outer.addWidget(row_widget)
                row_widgets.append(row_widget)
                if running and animate and index >= seen_before:
                    new_row_widgets.append(row_widget)
        if running:
            waiting = QLabel("正在按等待时间执行后续动作…" if not items else "继续等待并执行下一步…")
            waiting.setObjectName("mutedText")
            outer.addWidget(waiting)
        elapsed = int(report.get("elapsed_ms", 0))
        if skipped:
            footer = QLabel(
                f"计划时间 {report.get('started_clock', '')} · 没有启动程序，也没有补跑"
            )
            footer.setObjectName("mutedText")
            outer.addWidget(footer)
        elif not running:
            elapsed_text = f"{elapsed / 1000:.1f} 秒" if elapsed >= 100 else f"{elapsed} 毫秒"
            footer = QLabel(
                f"结束于 {report.get('finished_clock', '')} · 用时 {elapsed_text} · 共 {total} 步"
            )
            footer.setObjectName("mutedText")
            outer.addWidget(footer)
        return card, meter, row_widgets, new_row_widgets

    def _ask(self, title: str, text: str, confirm_text: str) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setText(text)
        confirm = box.addButton(confirm_text, QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        return box.clickedButton() is confirm
