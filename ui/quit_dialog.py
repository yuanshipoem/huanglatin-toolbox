"""退出确认对话框：与工具箱同源视觉语言的无边框卡片。

取代原来那张系统默认 QMessageBox——它跟精心打磨的悬浮球/主窗口完全脱节。
这里是一张柔和投影的圆角卡片：辉光电源徽标 + 关闭项清单 + 两枚按钮。

防误触是硬要求（悬浮球右键、托盘一点就走）：
- 「取消」是强调按钮且是默认按钮，回车 / Esc 都落到它；
- 「退出」做成危险描边次级按钮，必须主动点一下才生效。
"""

from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import (
    QEvent,
    QPointF,
    QRectF,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import agent_art as art
from .theme import Theme, glyph_icon, icon_pixmap

SHADOW = 26  # 投影画布留白，与主窗口同源


def _font(px: int, bold: bool = False) -> QFont:
    f = QFont()
    f.setPixelSize(px)
    f.setBold(bold)
    return f


# ---------------------------------------------------------------------------
# 辉光电源徽标
# ---------------------------------------------------------------------------


class _PowerBadge(QWidget):
    """一枚泛着辉光的电源符：呼应怀表的辉光管状态点。"""

    SIZE = 54

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setAttribute(Qt.WA_TranslucentBackground, True)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        accent = QColor(p.accent)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)

        mid = self.SIZE / 2.0
        # 外圈辉光：柔和径向渐变，浅色收敛、深色略亮
        glow_r = QRadialGradient(QPointF(mid, mid), self.SIZE / 2.0)
        halo = QColor(accent)
        halo.setAlpha(28 if not Theme.dark else 46)
        glow_r.setColorAt(0.0, halo)
        fade = QColor(accent)
        fade.setAlpha(0)
        glow_r.setColorAt(1.0, fade)
        painter.setPen(Qt.NoPen)
        painter.setBrush(glow_r)
        painter.drawEllipse(QRectF(0, 0, self.SIZE, self.SIZE))

        # 徽标底盘：柔底 + 发丝描边
        badge = QRectF(6, 6, self.SIZE - 12, self.SIZE - 12)
        painter.setBrush(QColor(p.accent_soft))
        painter.setPen(QPen(QColor(p.border), 1))
        painter.drawRoundedRect(badge, 12, 12)

        # 电源符：顶部开口的圆弧 + 竖线。用显式采样点画，避开 drawArc 角度歧义。
        cx, cy = mid, mid + 0.5
        r = 10.5
        pts = []
        for deg in range(-38, 221, 6):  # 缺口落在正上方（270°/-90°）
            a = math.radians(deg)
            pts.append(QPointF(cx + r * math.cos(a), cy + r * math.sin(a)))

        # 先铺一层低透明度的粗线做光晕，再叠清晰细线
        for width, alpha in ((6.0, 46), (2.4, 255)):
            tint = QColor(accent)
            tint.setAlpha(alpha)
            painter.setPen(QPen(tint, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            painter.setBrush(Qt.NoBrush)
            for i in range(len(pts) - 1):
                painter.drawLine(pts[i], pts[i + 1])
            painter.drawLine(QPointF(cx, cy - r - 2.0), QPointF(cx, cy - 1.0))
        painter.end()


# ---------------------------------------------------------------------------
# 关闭项
# ---------------------------------------------------------------------------


class _CloseItem(QFrame):
    """一行「将被关闭」的组件：图标 + 名称 + 注解。"""

    def __init__(self, glyph: str, name: str, note: str):
        super().__init__()
        self.setObjectName("quitCloseItem")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedHeight(46)

        row = QHBoxLayout(self)
        row.setContentsMargins(12, 0, 12, 0)
        row.setSpacing(11)

        p = Theme.palette()
        icon_label = QLabel()
        icon_label.setFixedSize(20, 20)
        icon_label.setPixmap(icon_pixmap(glyph_icon(glyph, 16, p.accent), 16))
        row.addWidget(icon_label, 0, Qt.AlignVCenter)

        text = QVBoxLayout()
        text.setSpacing(1)
        name_label = QLabel(name)
        name_label.setFont(_font(12, True))
        name_label.setStyleSheet(f"color:{p.text}; background:transparent;")
        note_label = QLabel(note)
        note_label.setFont(_font(10))
        note_label.setStyleSheet(f"color:{p.text_tertiary}; background:transparent;")
        text.addWidget(name_label)
        text.addWidget(note_label)
        row.addLayout(text, 1)

        # 右侧一道细竖线 + 小方块，像辉光管熄灭前的残影（QPainter 画，避免字体字形差异）
        self._mark = QWidget()
        self._mark.setFixedSize(16, 20)
        self._mark.setAttribute(Qt.WA_TranslucentBackground, True)
        self._mark.paintEvent = self._paint_mark
        row.addWidget(self._mark, 0, Qt.AlignVCenter)

    def _paint_mark(self, event) -> None:  # noqa: N802
        p = Theme.palette()
        painter = QPainter(self._mark)
        painter.setRenderHint(QPainter.Antialiasing, True)
        # 一个空心小方 + 下方一条短线，像素风"电源断开"记号
        painter.setPen(QPen(QColor(p.text_tertiary), 1.2))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(QRectF(4, 3, 8, 8), 2, 2)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p.separator))
        painter.drawRoundedRect(QRectF(6, 14, 4, 2), 1, 1)
        painter.end()

    def refresh(self) -> None:
        p = Theme.palette()
        bg = p.surface if not Theme.dark else p.surface_alt
        self.setStyleSheet(
            f"QFrame#quitCloseItem {{ background:{bg}; "
            f"border:1px solid {p.border}; border-radius:10px; }}"
        )


# ---------------------------------------------------------------------------
# 对话框
# ---------------------------------------------------------------------------


class QuitDialog(QDialog):
    """模态退出确认。ask() 返回 True 才真正退出。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        self._shadow_cache: Optional[QPixmap] = None
        self._shadow_key: Optional[tuple] = None
        self._confirmed = False
        self._remember = False  # 勾了「默认不再提醒」

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SHADOW, SHADOW, SHADOW, SHADOW)
        outer.setSpacing(0)

        self.shell = QFrame()
        self.shell.setObjectName("quitShell")
        self.shell.setAttribute(Qt.WA_StyledBackground, True)
        self.shell.setMinimumWidth(390)  # 让说明文字一行放得下
        outer.addWidget(self.shell)

        card = QVBoxLayout(self.shell)
        card.setContentsMargins(26, 24, 26, 22)
        card.setSpacing(0)

        p = Theme.palette()

        # ---- 头部：辉光徽标 + 系统标签 + 标题 ----
        head = QHBoxLayout()
        head.setSpacing(14)
        head.setAlignment(Qt.AlignVCenter)
        self.badge = _PowerBadge()
        head.addWidget(self.badge, 0, Qt.AlignVCenter)

        head_text = QVBoxLayout()
        head_text.setSpacing(3)
        sys_label = QLabel("SYSTEM · SHUTDOWN")
        sys_label.setFont(_font(9, True))
        sys_label.setStyleSheet(f"color:{p.accent}; background:transparent; letter-spacing:1px;")
        self.title_label = QLabel("退出黄拉丁工具箱")
        self.title_label.setFont(_font(19, True))
        self.title_label.setStyleSheet(f"color:{p.text}; background:transparent;")
        head_text.addWidget(sys_label)
        head_text.addWidget(self.title_label)
        head.addLayout(head_text, 1)
        card.addLayout(head)

        # 顶部一道极细的强调渐线，呼应赛博表盘的发丝刻度
        self.rule = QFrame()
        self.rule.setFixedHeight(1)
        self.rule.setObjectName("quitRule")
        card.addSpacing(18)
        card.addWidget(self.rule)
        card.addSpacing(16)

        # ---- 说明 ----
        self.desc = QLabel("确定要完全退出吗？退出后，下面这些会一起停下来：")
        self.desc.setFont(_font(11))
        self.desc.setWordWrap(True)
        self.desc.setStyleSheet(f"color:{p.text_secondary}; background:transparent;")
        card.addWidget(self.desc)
        card.addSpacing(12)

        # ---- 关闭项 ----
        self.items = [
            _CloseItem("clock", "桌面悬浮球", "赛博怀表 · 桌宠与完成提醒"),
            _CloseItem("grid", "粘贴面板", "剪贴板历史浮层"),
            _CloseItem("chip", "Agent 监视", "会话状态轮询"),
        ]
        for item in self.items:
            card.addWidget(item)
            card.addSpacing(6)
        card.addSpacing(4)

        # ---- 默认不再提醒：勾上后这次退出会记住，下次点退出直接走 ----
        self.remember_box = QCheckBox("默认不再提醒，下次直接退出")
        self.remember_box.setFont(_font(10))
        self.remember_box.setCursor(Qt.PointingHandCursor)
        self.remember_box.setObjectName("quitRemember")
        self.remember_box.toggled.connect(self._on_remember)
        card.addWidget(self.remember_box)
        card.addSpacing(10)

        # ---- 按钮 ----
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)

        self.quit_button = QPushButton("退出")
        self.quit_button.setObjectName("quitDanger")
        self.quit_button.setCursor(Qt.PointingHandCursor)
        self.quit_button.setFixedSize(84, 34)
        self.quit_button.clicked.connect(self._on_quit)

        self.cancel_button = QPushButton("取消")
        self.cancel_button.setObjectName("quitSafe")
        self.cancel_button.setCursor(Qt.PointingHandCursor)
        self.cancel_button.setFixedSize(84, 34)
        self.cancel_button.setDefault(True)
        self.cancel_button.setFocus()
        self.cancel_button.clicked.connect(self.reject)

        buttons.addWidget(self.quit_button)
        buttons.addWidget(self.cancel_button)
        card.addLayout(buttons)

        self._apply_sheet()
        # 先让布局算出内容尺寸，再固定下来（含四周投影留白）
        self.layout().activate()
        self.adjustSize()
        self.setFixedSize(self.size())

    def _apply_sheet(self) -> None:
        p = Theme.palette()
        controls = p.control_colors()
        self.shell.setStyleSheet(
            f"QFrame#quitShell {{ background:{p.window}; "
            f"border:1px solid {p.border}; border-radius:18px; }}"
        )
        self.rule.setStyleSheet(
            "QFrame#quitRule { border:none; border-radius:1px; "
            f"background:qlineargradient(x1:0,y1:0,x2:1,y2:0, "
            f"stop:0 {p.accent}, stop:1 {QColor(p.accent).lighter(150).name()}); }}"
        )
        # 取消：强调按钮，安全默认
        self.cancel_button.setStyleSheet(
            "QPushButton#quitSafe {"
            f"background:{controls['primary']}; color:{p.accent_text}; "
            "border:1px solid transparent; border-radius:9px; font-size:12px; font-weight:600;"
            "}"
            f"QPushButton#quitSafe:hover {{ background:{controls['hover']}; }}"
            f"QPushButton#quitSafe:pressed {{ background:{controls['pressed']}; }}"
            f"QPushButton#quitSafe:focus {{ border:2px solid {p.text_tertiary}; }}"
        )
        # 退出：危险描边次级，必须主动点
        danger = "#FF453A" if Theme.dark else "#E8605A"
        self.quit_button.setStyleSheet(
            "QPushButton#quitDanger {"
            f"background:transparent; color:{danger}; "
            f"border:1px solid {danger}; border-radius:9px; font-size:12px; font-weight:600;"
            "}"
            f"QPushButton#quitDanger:hover {{ background:{danger}; color:#FFFFFF; }}"
        )
        # 不再提醒：未勾用次级文字、勾上转强调色，像一行轻量设置项
        indicator_bg = p.surface_alt if Theme.dark else p.surface
        self.remember_box.setStyleSheet(
            "QCheckBox#quitRemember {"
            f"color:{p.text_secondary}; background:transparent; spacing:8px;"
            "}"
            "QCheckBox#quitRemember::indicator {"
            f"width:14px; height:14px; border-radius:4px; "
            f"border:1px solid {p.border}; background:{indicator_bg};"
            "}"
            "QCheckBox#quitRemember::indicator:checked {"
            f"background:{controls['primary']}; border:1px solid {controls['primary']};"
            "}"
            "QCheckBox#quitRemember::indicator:hover {"
            f"border:1px solid {p.accent};"
            "}"
        )
        for item in self.items:
            item.refresh()
        self.title_label.setStyleSheet(f"color:{p.text}; background:transparent;")
        self.desc.setStyleSheet(f"color:{p.text_secondary}; background:transparent;")

    def _on_remember(self, checked: bool) -> None:
        self._remember = bool(checked)

    def _on_quit(self) -> None:
        self._confirmed = True
        self.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        # 回车落到默认按钮（取消）；Esc 明确 reject。两条路都不退出。
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.cancel_button.click()
            return
        if event.key() == Qt.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.drawPixmap(0, 0, self._shadow_pixmap())
        painter.end()

    def _shadow_pixmap(self) -> QPixmap:
        key = (
            self.width(),
            self.height(),
            Theme.dark,
            round(self.devicePixelRatioF(), 2),
        )
        if self._shadow_cache is not None and self._shadow_key == key:
            return self._shadow_cache
        ratio = self.devicePixelRatioF()
        pixmap = art.device_pixmap(self.width(), self.height(), ratio)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        art.draw_soft_shadow(
            painter,
            QRectF(self.shell.geometry()),
            1.0,
            Theme.dark,
            spread=18.0,
            dy=6.0,
            radius=18.0,
            strength=0.9,
        )
        painter.end()
        self._shadow_cache = pixmap
        self._shadow_key = key
        return pixmap

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # 居于父窗口（或屏幕）中央
        center = None
        if self.parentWidget() is not None:
            center = self.parentWidget().frameGeometry().center()
        elif self.screen() is not None:
            center = self.screen().geometry().center()
        if center is not None:
            self.move(center - self.rect().center())
        # exec() 弹窗的激活事件在 showEvent 之后才落地，延后一拍设焦点才稳
        QTimer.singleShot(0, self.cancel_button.setFocus)

    @staticmethod
    def ask(parent=None):
        """返回 (是否确认退出, 是否勾了『默认不再提醒』)。"""
        dlg = QuitDialog(parent)
        dlg.exec()
        return dlg._confirmed, dlg._remember
