"""把硬件快照渲染成一张可分享的图文长图。

纯文本报告适合贴论坛，长图适合直接发群里、存相册。这里刻意不复用页面
控件——报告是一次性排版，用 QPainter 直接按"块"布局，行高与换行全部
自算，2 倍像素比输出，放大看边缘依然锐利。

布局分三步：先把内容整理成块 → 量出每块高度 → 再按 1:1 逻辑坐标绘制
（实际像素 ×2，由 devicePixelRatio 承担缩放）。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)

from core.hardware import HardwareSnapshot

from .theme import app_font, LIGHT, Palette, glyph_icon, icon_pixmap

# 输出尺寸（逻辑像素）：宽 1040 在微信/论坛里都清晰，再宽就出现横向滚动
REPORT_WIDTH = 1040
MARGIN = 46
CONTENT_WIDTH = REPORT_WIDTH - MARGIN * 2

ACCENT = "#0071E3"
SAFE = "#34B464"
WARN = "#F0A32E"
DANGER = "#FA5A5A"
CPU_COLOR = "#0A84FF"
GPU_COLOR = "#FF6B8A"


def _font(size: int, bold: bool = False) -> QFont:
    return app_font(size, bold)


def _gb(value: float) -> str:
    """字节 → 人类可读容量。"""
    size = float(value or 0)
    if size >= 1024 ** 4:
        return f"{size / 1024 ** 4:.1f} TB"
    if size >= 1024 ** 3:
        return f"{size / 1024 ** 3:.0f} GB"
    if size >= 1024 ** 2:
        return f"{size / 1024 ** 2:.0f} MB"
    return f"{size:.0f} B"


def _level_color(percent: float) -> QColor:
    if percent >= 85:
        return QColor(DANGER)
    if percent >= 60:
        return QColor(WARN)
    return QColor(SAFE)


# ---------------------------------------------------------------------------
# 内容模型
# ---------------------------------------------------------------------------


Row = Tuple[str, str, str]  # (图标名, 标签, 值)


def _sections(snapshot: HardwareSnapshot) -> List[Tuple[str, List[Row]]]:
    """把快照整理成「分组 → 行」。空字段直接跳过，不留下空白行。"""
    core: List[Row] = [
        ("chip", "处理器", snapshot.cpu_name or "未知"),
        (
            "layers",
            "核心 / 线程",
            f"{snapshot.cpu_physical or '?'} 核 {snapshot.cpu_logical or '?'} 线程"
            + (f"　最高 {snapshot.cpu_max_mhz:.0f} MHz" if snapshot.cpu_max_mhz else ""),
        ),
    ]
    if snapshot.computer_model:
        core.append(("tower", "电脑型号", snapshot.computer_model))
    core.append(("gpu", "显卡", "\n".join(snapshot.gpu_names) if snapshot.gpu_names else "未获取到"))
    memory_text = snapshot.memory_gb
    if snapshot.memory_sticks:
        memory_text += "　（" + " + ".join(snapshot.memory_sticks) + "）"
    core.append(("layers", "内存", memory_text))
    core.append(("gear", "主板", snapshot.motherboard))
    core.append(("info", "BIOS", snapshot.bios))

    devices: List[Row] = []
    if snapshot.disk_models:
        devices.append(("drive", "物理磁盘", "\n".join(snapshot.disk_models)))
    devices.append(("sound", "声卡", snapshot.audio_device or "未检测到"))
    devices.append(("network", "网卡", snapshot.net_adapter or "未检测到"))
    if snapshot.network_ips:
        devices.append(("network", "网络地址", "\n".join(snapshot.network_ips)))
    if snapshot.screen_info:
        devices.append(("monitor", "显示器", snapshot.screen_info))
    if snapshot.battery:
        devices.append(("battery", "电池", snapshot.battery))

    system: List[Row] = [
        ("tower", "操作系统", f"{snapshot.os_name} {snapshot.os_version} ({snapshot.architecture})"),
    ]
    if snapshot.install_date:
        system.append(("clock", "安装日期", snapshot.install_date))
    if snapshot.computer_name:
        system.append(("monitor", "计算机名", snapshot.computer_name))
    system.append(("clock", "运行时间", snapshot.uptime_text))

    return [("核心硬件", core), ("存储与外设", devices), ("操作系统", system)]


def _total_disk_bytes(snapshot: HardwareSnapshot) -> float:
    return sum(float(disk.get("total", 0) or 0) for disk in snapshot.disks)


# ---------------------------------------------------------------------------
# 绘制
# ---------------------------------------------------------------------------


class _Poster:
    """按逻辑坐标向下堆叠绘制，y 游标即当前内容底部。"""

    ROW_ICON = 26
    LABEL_WIDTH = 132

    def __init__(self, snapshot: HardwareSnapshot, metrics: Dict[str, float], temps: Tuple[float, float]):
        self.snapshot = snapshot
        self.metrics = metrics or {}
        self.cpu_temp, self.gpu_temp = temps or (0.0, 0.0)
        self.palette: Palette = LIGHT
        self.y = 0.0
        self.logo = self._load_logo()

    @staticmethod
    def _load_logo():
        from .theme import LOGO_SOURCES, Theme, logo_name

        filename, _name = LOGO_SOURCES.get(logo_name(Theme.logo), LOGO_SOURCES["default"])
        path = Path(__file__).resolve().parent.parent / "assets" / filename
        if not path.exists():
            return None
        from PySide6.QtGui import QPixmap

        pixmap = QPixmap(str(path))
        return pixmap if not pixmap.isNull() else None

    # ---------- 小工具 ----------

    def _value_font(self) -> QFont:
        return _font(13)

    @staticmethod
    def _value_width() -> float:
        return CONTENT_WIDTH - _Poster.ROW_ICON - 30 - _Poster.LABEL_WIDTH - 24

    def row_height(self, row: Row) -> float:
        flags = int(Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignVCenter)
        rect = QFontMetrics(self._value_font()).boundingRect(
            0, 0, int(self._value_width()), 2000, flags, row[2] or "未知"
        )
        return max(34.0, float(rect.height()) + 16)

    # ---------- 各区块高度 ----------

    def header_height(self) -> float:
        return 148.0

    def kpi_height(self) -> float:
        return 118.0

    def section_block_height(self, rows: Sequence[Row]) -> float:
        """小标题(30) + 卡片(行高合计 + 上下内边距 16) + 区块间距(22)。"""
        return 30.0 + (sum(self.row_height(row) for row in rows) + 16.0) + 22.0

    def disks_block_height(self) -> float:
        rows = max(1, len(self.snapshot.disks))
        return 30.0 + (62.0 * rows + 16.0) + 22.0

    def footer_height(self) -> float:
        return 96.0

    def total_height(self) -> float:
        height = self.header_height() + self.kpi_height() + 26
        for _title, rows in _sections(self.snapshot):
            height += self.section_block_height(rows)
        height += self.disks_block_height()
        height += self.footer_height()
        return height + MARGIN

    # ---------- 绘制 ----------

    def paint(self, painter: QPainter) -> None:
        self._paint_background(painter)
        self._paint_header(painter)
        self._paint_kpi(painter)
        for title, rows in _sections(self.snapshot):
            self._paint_section(painter, title, rows)
        self._paint_disks(painter)
        self._paint_footer(painter)

    def _hardware_summary(self) -> str:
        """标题下的硬件速览：处理器 + 显卡，一行说清这台机器的身份。"""
        parts = []
        if self.snapshot.cpu_name:
            parts.append(self.snapshot.cpu_name)
        if self.snapshot.gpu_names:
            parts.append(self.snapshot.gpu_names[0])
        return "　·　".join(parts) or "系统信息自动采集"

    def _paint_background(self, painter: QPainter) -> None:
        painter.fillRect(QRectF(0, 0, REPORT_WIDTH, self.total_height()), QColor(self.palette.window))
        gradient = QLinearGradient(QPointF(0, 0), QPointF(0, 240))
        tint = QColor(ACCENT)
        tint.setAlpha(26)
        gradient.setColorAt(0.0, tint)
        gradient.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillRect(QRectF(0, 0, REPORT_WIDTH, 240), gradient)

    def _paint_header(self, painter: QPainter) -> None:
        p = self.palette
        top = MARGIN
        logo_size = 62.0
        text_x = MARGIN
        if self.logo is not None:
            painter.save()
            path = QPainterPath()
            path.addRoundedRect(QRectF(MARGIN, top, logo_size, logo_size), 16, 16)
            painter.setClipPath(path)
            painter.drawPixmap(QRectF(MARGIN, top, logo_size, logo_size), self.logo, QRectF(self.logo.rect()))
            painter.restore()
            text_x = MARGIN + logo_size + 18
        else:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(p.accent_soft))
            painter.drawRoundedRect(QRectF(MARGIN, top, logo_size, logo_size), 16, 16)
            painter.drawPixmap(MARGIN + 17, top + 17, icon_pixmap(glyph_icon("chip", 28, ACCENT), 28))
            text_x = MARGIN + logo_size + 18

        painter.setFont(_font(30, True))
        painter.setPen(QColor(p.text))
        painter.drawText(QRectF(text_x, top - 2, 620, 40), Qt.AlignLeft | Qt.AlignVCenter, "硬件检测报告")
        painter.setFont(_font(12))
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(
            QRectF(text_x, top + 38, 640, 24),
            Qt.AlignLeft | Qt.AlignVCenter,
            f"{self.snapshot.computer_name or '本机'}　·　{datetime.now():%Y-%m-%d %H:%M:%S}",
        )
        painter.drawText(
            QRectF(text_x, top + 62, 620, 22),
            Qt.AlignLeft | Qt.AlignVCenter,
            QFontMetrics(_font(12)).elidedText(
                self._hardware_summary(), Qt.ElideRight, int(REPORT_WIDTH - text_x - MARGIN - 180)
            ),
        )

        # 右上角系统胶囊
        os_text = f"{self.snapshot.os_name or 'Windows'} {self.snapshot.architecture or ''}".strip()
        chip_font = _font(11, True)
        width = QFontMetrics(chip_font).horizontalAdvance(os_text) + 30
        chip_rect = QRectF(REPORT_WIDTH - MARGIN - width, top + 6, width, 30)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p.accent_soft))
        painter.drawRoundedRect(chip_rect, 15, 15)
        painter.setFont(chip_font)
        painter.setPen(QColor(ACCENT))
        painter.drawText(chip_rect, Qt.AlignCenter, os_text)
        self.y = MARGIN + self.header_height()

    def _paint_kpi(self, painter: QPainter) -> None:
        p = self.palette
        snapshot = self.snapshot
        memory_used = float(self.metrics.get("memory", 0) or 0)
        tiles = [
            (
                "处理器",
                f"{snapshot.cpu_physical or '?'} 核 {snapshot.cpu_logical or '?'} 线程",
                f"当前负载 {self.metrics.get('cpu', 0):.0f}%",
                CPU_COLOR,
            ),
            (
                "内存",
                snapshot.memory_gb,
                f"占用 {memory_used:.0f}%" if memory_used else (f"{len(snapshot.memory_sticks)} 根内存条" if snapshot.memory_sticks else ""),
                "#5E5CE6",
            ),
            (
                "存储",
                _gb(_total_disk_bytes(snapshot)) if snapshot.disks else "未获取",
                f"{len(snapshot.disks)} 个分区" if snapshot.disks else "",
                "#32ADE6",
            ),
            (
                "温度",
                f"{self.cpu_temp:.0f} °C" if self.cpu_temp > 0 else "不可用",
                f"显卡 {self.gpu_temp:.0f} °C" if self.gpu_temp > 0 else "显卡不可用",
                GPU_COLOR,
            ),
        ]

        gap = 14.0
        tile_width = (CONTENT_WIDTH - gap * 3) / 4
        top = self.y + 4
        for index, (label, value, sub, color) in enumerate(tiles):
            rect = QRectF(MARGIN + index * (tile_width + gap), top, tile_width, self.kpi_height() - 12)
            painter.setPen(QPen(QColor(p.border), 1))
            painter.setBrush(QColor(p.surface))
            painter.drawRoundedRect(rect, 16, 16)

            # 左侧一道竖色条，标识这一格的主题
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(QRectF(rect.left() + 16, rect.top() + 18, 3, 34), 1.5, 1.5)

            painter.setFont(_font(11))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(
                QRectF(rect.left() + 28, rect.top() + 14, rect.width() - 40, 18),
                Qt.AlignLeft | Qt.AlignVCenter,
                label,
            )
            value_font = _font(20, True)
            painter.setFont(value_font)
            painter.setPen(QColor(p.text))
            metrics = QFontMetrics(value_font)
            value_text = metrics.elidedText(value, Qt.ElideRight, int(rect.width() - 40))
            painter.drawText(
                QRectF(rect.left() + 28, rect.top() + 34, rect.width() - 40, 28),
                Qt.AlignLeft | Qt.AlignVCenter,
                value_text,
            )
            if sub:
                painter.setFont(_font(10))
                painter.setPen(QColor(p.text_secondary))
                painter.drawText(
                    QRectF(rect.left() + 28, rect.top() + 64, rect.width() - 40, 18),
                    Qt.AlignLeft | Qt.AlignVCenter,
                    QFontMetrics(_font(10)).elidedText(sub, Qt.ElideRight, int(rect.width() - 40)),
                )
        self.y = top + self.kpi_height() - 12 + 20

    def _paint_section(self, painter: QPainter, title: str, rows: Sequence[Row]) -> None:
        p = self.palette
        painter.setFont(_font(11, True))
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(QRectF(MARGIN, self.y, CONTENT_WIDTH, 20), Qt.AlignLeft | Qt.AlignVCenter, title)
        self.y += 30

        card = QRectF(
            MARGIN, self.y, CONTENT_WIDTH, sum(self.row_height(row) for row in rows) + 16
        )
        painter.setPen(QPen(QColor(p.border), 1))
        painter.setBrush(QColor(p.surface))
        painter.drawRoundedRect(card, 18, 18)

        row_top = card.top() + 8
        for index, row in enumerate(rows):
            self._paint_row(painter, row, row_top)
            row_top += self.row_height(row)
            if index != len(rows) - 1:
                painter.setPen(QPen(QColor(p.separator), 1))
                painter.drawLine(
                    QPointF(card.left() + 22, row_top), QPointF(card.right() - 22, row_top)
                )
        self.y = card.bottom() + 22

    def _paint_row(self, painter: QPainter, row: Row, top: float) -> None:
        p = self.palette
        glyph, label, value = row
        height = self.row_height(row)
        center_y = top + height / 2

        # 图标徽章
        badge = QRectF(MARGIN + 16, center_y - self.ROW_ICON / 2, self.ROW_ICON, self.ROW_ICON)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p.accent_soft))
        painter.drawRoundedRect(badge, 8, 8)
        painter.drawPixmap(
            QPointF(badge.center().x() - 7, badge.center().y() - 7),
            icon_pixmap(glyph_icon(glyph, 14, ACCENT), 14),
        )

        # 标签
        painter.setFont(_font(12))
        painter.setPen(QColor(p.text_secondary))
        painter.drawText(
            QRectF(MARGIN + self.ROW_ICON + 30, top, self.LABEL_WIDTH, height),
            Qt.AlignLeft | Qt.AlignVCenter,
            label,
        )

        # 值
        painter.setFont(self._value_font())
        painter.setPen(QColor(p.text))
        painter.drawText(
            QRectF(
                MARGIN + self.ROW_ICON + 30 + self.LABEL_WIDTH,
                top,
                self._value_width(),
                height,
            ),
            int(Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignVCenter),
            value or "未知",
        )

    def _paint_disks(self, painter: QPainter) -> None:
        p = self.palette
        disks = self.snapshot.disks
        painter.setFont(_font(11, True))
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(QRectF(MARGIN, self.y, CONTENT_WIDTH, 20), Qt.AlignLeft | Qt.AlignVCenter, "磁盘分区")
        self.y += 30

        card = QRectF(MARGIN, self.y, CONTENT_WIDTH, 62.0 * max(1, len(disks)) + 16.0)
        painter.setPen(QPen(QColor(p.border), 1))
        painter.setBrush(QColor(p.surface))
        painter.drawRoundedRect(card, 18, 18)

        if not disks:
            painter.setFont(_font(12))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(card, Qt.AlignCenter, "未获取到分区信息")
            self.y = card.bottom() + 22
            return

        bar_top = card.top() + 20
        for disk in disks:
            percent = float(disk.get("percent", 0) or 0)
            mount = disk.get("mount", "?")
            fs = disk.get("fstype", "")
            total = float(disk.get("total", 0) or 0)
            used = float(disk.get("used", 0) or 0)

            painter.setFont(_font(13, True))
            painter.setPen(QColor(p.text))
            painter.drawText(QRectF(card.left() + 22, bar_top - 4, 120, 22), Qt.AlignLeft | Qt.AlignVCenter, mount)
            painter.setFont(_font(10))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(
                QRectF(card.left() + 22 + QFontMetrics(_font(13, True)).horizontalAdvance(mount) + 8, bar_top - 4, 120, 22),
                Qt.AlignLeft | Qt.AlignVCenter,
                fs,
            )
            painter.setFont(_font(11))
            painter.setPen(QColor(p.text_secondary))
            painter.drawText(
                QRectF(card.left() + 200, bar_top - 4, card.width() - 300, 22),
                Qt.AlignLeft | Qt.AlignVCenter,
                f"已用 {_gb(used)} / {_gb(total)}　剩余 {_gb(max(0.0, total - used))}",
            )
            painter.setFont(_font(12, True))
            painter.setPen(_level_color(percent))
            painter.drawText(
                QRectF(card.right() - 100, bar_top - 4, 78, 22),
                Qt.AlignRight | Qt.AlignVCenter,
                f"{percent:.0f}%",
            )

            track = QRectF(card.left() + 22, bar_top + 24, card.width() - 44, 9)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(p.surface_alt))
            painter.drawRoundedRect(track, 4.5, 4.5)
            filled = QRectF(track)
            filled.setWidth(max(6.0, track.width() * min(100.0, percent) / 100.0))
            painter.setBrush(_level_color(percent))
            painter.drawRoundedRect(filled, 4.5, 4.5)
            bar_top += 62

        self.y = card.bottom() + 22

    def _paint_footer(self, painter: QPainter) -> None:
        p = self.palette
        painter.setPen(QPen(QColor(p.separator), 1))
        painter.drawLine(
            QPointF(MARGIN, self.y + 6), QPointF(REPORT_WIDTH - MARGIN, self.y + 6)
        )
        painter.setFont(_font(11))
        painter.setPen(QColor(p.text_tertiary))
        painter.drawText(
            QRectF(MARGIN, self.y + 18, CONTENT_WIDTH, 20),
            Qt.AlignLeft | Qt.AlignVCenter,
            "黄拉丁工具箱 · 硬件检测报告",
        )
        painter.drawText(
            QRectF(MARGIN, self.y + 18, CONTENT_WIDTH, 20),
            Qt.AlignRight | Qt.AlignVCenter,
            f"生成于 {datetime.now():%Y-%m-%d %H:%M}",
        )


def render_report_image(
    snapshot: HardwareSnapshot,
    metrics: Optional[Dict[str, float]] = None,
    temps: Tuple[float, float] = (0.0, 0.0),
) -> QImage:
    """渲染报告长图，返回 2 倍像素比的 QImage（未落盘）。

    设了 devicePixelRatio 之后 QPainter 会自己按比例放大，所以这里按逻辑
    坐标绘制即可，不要再手动 scale——否则会画到画布外面去。
    """
    poster = _Poster(snapshot, metrics or {}, temps)
    height = int(poster.total_height())
    ratio = 2.0
    image = QImage(int(REPORT_WIDTH * ratio), int(height * ratio), QImage.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(ratio)
    image.fill(QColor(LIGHT.window))

    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.TextAntialiasing, True)
    poster.paint(painter)
    painter.end()
    return image


def save_report_image(
    path: str,
    snapshot: HardwareSnapshot,
    metrics: Optional[Dict[str, float]] = None,
    temps: Tuple[float, float] = (0.0, 0.0),
) -> Tuple[bool, str]:
    """渲染并保存为 PNG，返回 (是否成功, 提示)。"""
    image = render_report_image(snapshot, metrics, temps)
    if image.isNull():
        return False, "渲染报告图片失败"
    if image.save(path, "PNG"):
        return True, path
    return False, "写入 PNG 失败，请检查目标文件夹权限"
