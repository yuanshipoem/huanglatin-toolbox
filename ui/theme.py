"""主题、配色与矢量图标。

所有颜色集中在 Palette / CATEGORY_TINTS 中，界面组件只从这里取色，
浅色与深色模式切换时无需逐个控件改样式。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .ink_icons import render_icon_pixmap, render_tile_pixmap

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QGuiApplication,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)


@dataclass(frozen=True)
class Palette:
    window: str
    sidebar: str
    surface: str
    surface_alt: str
    surface_hover: str
    surface_selected: str
    text: str
    text_secondary: str
    text_tertiary: str
    accent: str
    accent_soft: str
    accent_text: str
    border: str
    separator: str
    scroll_handle: str
    icon_tint: str
    window_btn: str
    window_btn_hover: str
    custom_badge: str
    accent_on_soft: str = ""  # 强调色柔底上的小字；空串则沿用 accent
    accent_hover: str = ""  # 主按钮悬停
    danger: str = "#B93832"
    danger_soft: str = "#FFF0EE"
    focus: str = "#175EAD"
    shadow: str = "#16263D"
    primary_hover: str = ""
    primary_pressed: str = ""
    # 实色强调填充与“表面上的强调文字”分开取色：醇黑主题靠它托住白字，
    # 同时保留更亮的 accent 给深色表面上的链接、选中态和描边。
    accent_fill: str = ""
    scroll_track: str = ""

    def control_colors(self) -> dict[str, str]:
        text = self.accent_text
        primary = self.accent_fill or self.accent
        return {
            "primary": primary, "primary_fg": text,
            "hover": self.primary_hover or self.accent_hover or primary,
            "pressed": self.primary_pressed or self.primary_hover or self.accent_hover or primary,
            "secondary": self.surface_alt, "secondary_fg": self.text, "secondary_hover": self.surface_hover,
            "soft": self.accent_soft, "soft_fg": self.accent_on_soft or self.accent,
            "quiet": "transparent", "quiet_fg": self.text_secondary,
            "focus": self.focus, "focus_contrast": "#FFFFFF" if QColor(text).lightnessF() < .55 else "#121212",
            "disabled": self.surface_alt, "disabled_fg": self.text_tertiary,
        }


# 外延尺寸只在这里定义；组件按语义角色取，不再写各自近似的按钮。
RADIUS = {"control": 8, "card": 12, "inner": 6, "pill": 5}
CONTROL = {"height": 34, "compact": 30, "padding": 14, "gap": 8, "border": 1, "focus": 2}
SPACING = {"page": 16, "group": 12, "list": 8, "micro": 4}
TYPE = {"label": 12, "body": 13, "title": 15, "hero": 28, "badge": 11}
ELEVATION = (("card", 2, 8, 0.09), ("float", 8, 22, 0.19))


LIGHT = Palette(
    window="#F5F5F7",
    sidebar="#F2F2F4",
    surface="#FFFFFF",
    surface_alt="#F5F5F7",
    surface_hover="#FAFAFC",
    surface_selected="#EAF2FD",
    text="#1D1D1F",
    text_secondary="#5F5F64",
    text_tertiary="#6F6F74",
    accent="#0071E3",
    accent_fill="#0071E3",
    accent_hover="#0062C4",
    primary_pressed="#004FA3",
    accent_soft="#EAF3FD",
    accent_text="#FFFFFF",
    accent_on_soft="#005FC4",
    border="#E8E8ED",
    separator="#E5E5EA",
    scroll_handle="#86868B",
    scroll_track="#EBEBF0",
    icon_tint="#6F6F74",
    window_btn="#6F6F74",
    window_btn_hover="#E8E8ED",
    custom_badge="#8E7CC3",
)

DARK = Palette(
    focus="#8CC8FF",
    danger="#FF867C",
    danger_soft="#3C2524",
    shadow="#000000",
    primary_pressed="#0664C5",
    window="#1C1C1E",
    sidebar="#232325",
    surface="#2C2C2E",
    surface_alt="#3A3A3C",
    surface_hover="#343436",
    surface_selected="#1E3A5F",
    text="#F5F5F7",
    text_secondary="#B4B4BA",
    text_tertiary="#A8A8AD",
    # 亮蓝留给深色表面上的文字与描边；实色按钮用较深的填充托住白字。
    accent="#5CB3FF",
    accent_fill="#0A72D6",
    accent_on_soft="#5CB3FF",
    accent_hover="#0874E0",
    accent_soft="#1C3552",
    accent_text="#FFFFFF",
    primary_hover="#0874E0",
    border="#3A3A3C",
    separator="#38383A",
    scroll_handle="#98989D",
    scroll_track="#3A3A3C",
    icon_tint="#98989D",
    window_btn="#98989D",
    window_btn_hover="#3A3A3C",
    custom_badge="#B39DDB",
)

# 「黄鼹鼠」浅色主题：奶白为主体、姜黄做强调，偶尔点缀深墨绿（取自鼹鼠 logo
# 的暖色一面）。整体是温暖、柔和、带一点手作感的白昼界面。
CREAM = Palette(
    window="#FBF6EA",          # 奶白主背景（鼹鼠高光色，略暖）
    sidebar="#F6EFDC",        # 侧边栏奶白更深一档
    surface="#FFFDF6",        # 卡片：最亮的奶白
    surface_alt="#F3EAD4",    # 次级表面（暖沙）
    surface_hover="#FBF4E2",  # 悬停
    surface_selected="#F7E9C4",  # 选中（姜黄柔底）
    text="#3A3426",           # 主文字：暖深棕
    text_secondary="#6A5F48", # 次级文字：暖灰棕（压深到 ≥5:1）
    text_tertiary="#786A4E",  # 更淡的沙色（≥4.5:1，小字可读）
    focus="#805512",
    danger="#A32F27",
    danger_soft="#F7E5DD",
    shadow="#4B341A",
    # 暖底配深墨字：悬停、按下用更明亮的姜黄来托住小字（5.8 / 6.9），
    # 不再沿用会压暗前景的旧 hover/pressed。
    primary_hover="#E09A35",
    primary_pressed="#EDAA50",
    accent="#D98A1F",         # 姜黄强调（指示灯橙黄，略压深保证可读）
    accent_fill="#D98A1F",
    accent_hover="#BF7617",
    accent_soft="#F6E3B8",    # 强调柔底
    accent_text="#3A2A10",    # 强调色上的深棕文字（姜黄底配深字，对比度更佳）
    border="#E9DFC4",         # 边框（暖米）
    separator="#E5D9B8",      # 分隔线
    scroll_handle="#8B7650",  # 滚动条（静息滑块与表面 ≥3:1）
    scroll_track="#EADDC0",  # 滚动条轨道：比卡片略深一档
    icon_tint="#8A7C5E",      # 图标
    window_btn="#786A4E",     # 窗口按钮（小字/图标也需要 3:1 以上）
    window_btn_hover="#E9DFC4",
    custom_badge="#D98A1F",   # 自定义徽标
    accent_on_soft="#8A5210", # 姜黄柔底上的小字：压深到 5:1
)

# 「暗鼹鼠」深色主题：取自「黄鼹鼠的复古终端时光」logo 的配色——深墨绿背景、
# 米黄 CRT 外壳、姜黄指示灯、像素灰绿。整体是一台老式 CRT 一体机的氛围。
RETRO = Palette(
    window="#2E3A2F",          # 深墨绿背景（logo 底色）
    sidebar="#263026",        # 侧边栏更深一档
    surface="#3A463A",        # 卡片：墨绿里再亮一档
    surface_alt="#344034",    # 次级表面
    surface_hover="#41503F",  # 悬停
    surface_selected="#4A5A3E",  # 选中（带一点像素绿）
    text="#F5EFD8",           # 奶白文字（logo 高光色）
    text_secondary="#C2CFAD", # 像素灰绿（次级文字，提亮保证可读）
    text_tertiary="#A3B496", # 更淡的灰绿（提亮到 4.5:1，小字清晰可读）
    focus="#FFD28A",
    danger="#FF9B8F",
    danger_soft="#412E2A",
    shadow="#000000",
    primary_hover="#FFCA79",
    primary_pressed="#E3A23F",
    accent="#F0AE45",         # 姜黄指示灯（强调色；提亮后压得住墨绿与选中底）
    accent_fill="#F0AE45",
    accent_hover="#FFBE59",
    accent_soft="#3E4A2A",    # 强调色柔底：墨绿里偏暖的一档，不再是突兀的棕色
    accent_text="#241C08",    # 强调色上的深色文字
    border="#465242",         # 边框
    separator="#4A5648",      # 分隔线（比卡片 surface 亮一档，发丝线/网格才看得见）
    scroll_handle="#A3B496",  # 滚动条（比原稿更亮，静息可见）
    scroll_track="#344034",  # 滚动条轨道
    icon_tint="#C2CFAD",      # 图标
    window_btn="#C2CFAD",     # 窗口按钮
    window_btn_hover="#41503F",
    custom_badge="#E8A33C",   # 自定义徽标
)


# 四套主题的注册表：设置面板按此渲染选项，key 是持久化到 state.json 的值。
THEMES: dict[str, Palette] = {
    "light": LIGHT,
    "cream": CREAM,
    "dark": DARK,
    "retro": RETRO,
}

# 主题显示名（设置面板用）
THEME_NAMES = {
    "light": "轻灵",
    "cream": "黄鼹鼠",
    "dark": "醇黑",
    "retro": "暗鼹鼠",
}

# 主题按明暗分组，设置面板据此渲染「浅色 / 深色」两个分区。
THEME_GROUPS = (
    ("浅色", ("light", "cream")),
    ("深色", ("dark", "retro")),
)

# 每个主题 key 属于明还是暗（dark 布尔据此同步）
_LIGHT_KEYS = {"light", "cream"}

# 主题模式：跟随系统 / 固定浅色 / 固定深色
THEME_MODES = ("system", "light", "dark")
THEME_MODE_NAMES = {"system": "跟随系统", "light": "浅色", "dark": "深色"}


def system_is_dark() -> bool:
    """读取当前系统配色方案（Windows 设置里的「选择颜色」）。

    PySide6 以 QGuiApplication.styleHints().colorScheme() 暴露；拿不到时
    保守回退浅色。调用前需已创建 QApplication。
    """
    try:
        app = QGuiApplication.instance()
        if app is None:
            return False
        scheme = app.styleHints().colorScheme()
        return scheme == Qt.ColorScheme.Dark
    except Exception:
        return False

# 字号档位：基准值乘以系数后再四舍五入。所有字号都经 Theme.px() 换算，
# 设置里切档即可整体放大/缩小，不必逐个控件改。
FONT_SCALES = {
    "compact": 0.9,
    "normal": 1.0,
    "large": 1.12,
}
FONT_SIZE_NAMES = {"compact": "紧凑", "normal": "标准", "large": "宽松"}


class Theme:
    """全局主题状态。

    顶层 `theme_mode` 决定明暗来源：
      - system：跟随 Windows 配色方案，系统浅色→light_theme，系统深色→dark_theme；
      - light：固定浅色，用 light_theme；
      - dark：固定深色，用 dark_theme。

    用户各自选定一套「浅色主题」和一套「深色主题」（light_theme / dark_theme）。
    `dark` 是派生值（当前实际明暗态），`mode()` 是当前生效的整套配色 key。
    标题栏按钮切换明暗时，若处于 system 模式会自动切到固定模式（用户显式覆盖）。

    浅色组：轻灵(light)、黄鼹鼠(cream)；深色组：醇黑(dark)、暗鼹鼠(retro)。
    """

    # 用户选定的两套主题（各自属于明/暗组）
    light_theme: str = "light"
    dark_theme: str = "dark"
    # 顶层模式：system / light / dark
    theme_mode: str = "system"
    # 当前明暗态（派生，标题栏按钮切换的就是它）
    dark: bool = False
    logo: str = "default"
    font_size: str = "normal"

    @classmethod
    def px(cls, size: float) -> int:
        """把设计基准字号换算成当前档位的实际像素尺寸。"""
        scale = FONT_SCALES.get(cls.font_size, 1.0)
        return max(1, int(round(size * scale)))

    @classmethod
    def set_font_size(cls, key: str) -> None:
        cls.font_size = key if key in FONT_SCALES else "normal"

    @classmethod
    def _normalize(cls, key: str, light: bool) -> str:
        """把 key 归一到对应组里的合法值，非法则回退组内默认。"""
        allowed = {"light", "cream"} if light else {"dark", "retro"}
        return key if key in allowed else ("light" if light else "dark")

    @classmethod
    def set_theme_mode(cls, mode: str) -> None:
        """设置顶层模式（system/light/dark）；system 模式下立即刷新明暗态。"""
        cls.theme_mode = mode if mode in THEME_MODES else "system"
        cls.sync_system_dark()

    @classmethod
    def sync_system_dark(cls) -> bool:
        """system 模式下按系统方案刷新 dark，返回是否发生变化。"""
        if cls.theme_mode != "system":
            return False
        new_dark = system_is_dark()
        changed = new_dark != cls.dark
        cls.dark = new_dark
        return changed

    @classmethod
    def set_pair(
        cls,
        light_theme: str,
        dark_theme: str,
        dark: bool | None = None,
        theme_mode: str | None = None,
    ) -> None:
        """设置浅/深两套主题、顶层模式与当前明暗态。

        dark 为 None 时按主题模式推导（system 读系统、light→False、dark→True）。
        """
        cls.light_theme = cls._normalize(light_theme, True)
        cls.dark_theme = cls._normalize(dark_theme, False)
        if theme_mode is not None:
            cls.theme_mode = theme_mode if theme_mode in THEME_MODES else "system"
        if dark is None:
            if cls.theme_mode == "system":
                cls.dark = system_is_dark()
            else:
                cls.dark = cls.theme_mode == "dark"
        else:
            cls.dark = bool(dark)

    @classmethod
    def choose(cls, key: str) -> None:
        """设置面板里选中某套「方案」：只记录，不改变当前明暗态。

        这与顶层模式（system/light/dark）解耦——选浅色方案不代表立刻切到浅色，
        要先在模式段里选「浅色」或直接由跟随系统决定明暗。
        """
        if key in {"light", "cream"}:
            cls.light_theme = key
        elif key in {"dark", "retro"}:
            cls.dark_theme = key

    @classmethod
    def apply_settings(cls, ui: dict) -> None:
        """从 ui 设置字典恢复主题状态（含旧字段的迁移）。

        新结构：theme_mode / light_theme / dark_theme；旧结构只有
        light_theme / dark_theme / dark（固定模式）或更早的 theme（四态 key）。
        迁移规则：旧 dark 布尔 → theme_mode = dark ? "dark" : "light"，
        这样老用户不会突然变成「跟随系统」。
        """
        cls.set_font_size(str(ui.get("font_size", "normal")))
        if "theme_mode" in ui:
            cls.set_pair(
                ui.get("light_theme", "light"),
                ui.get("dark_theme", "dark"),
                dark=None,
                theme_mode=str(ui["theme_mode"]),
            )
            return
        if "light_theme" in ui or "dark_theme" in ui:
            legacy_mode = "dark" if ui.get("dark") else "light"
            cls.set_pair(
                ui.get("light_theme", "light"),
                ui.get("dark_theme", "dark"),
                dark=None,
                theme_mode=legacy_mode,
            )
            return
        # 更早的 theme 字段：四态 key
        legacy = ui.get("theme")
        if legacy in {"light", "cream"}:
            cls.set_pair(legacy, "dark", theme_mode="light")
        elif legacy in {"dark", "retro"}:
            cls.set_pair("light", legacy, theme_mode="dark")
        else:
            cls.set_pair("light", "dark", theme_mode="light")

    @classmethod
    def mode(cls) -> str:
        """当前生效的主题 key（派生）。"""
        return cls.dark_theme if cls.dark else cls.light_theme

    @classmethod
    def set_mode(cls, mode: str) -> None:
        """兼容旧接口：按旧的四态 key 设置（读取旧 state.json 用）。"""
        cls.choose(mode)

    @classmethod
    def palette(cls) -> Palette:
        return THEMES.get(cls.mode(), LIGHT)

    @classmethod
    def toggle(cls) -> Palette:
        """标题栏按钮：切换明暗。

        system 模式下用户显式点按钮 → 转为固定模式（记住这次覆盖），
        这样系统再变化不会把用户的手动选择冲掉。
        """
        cls.dark = not cls.dark
        cls.theme_mode = "dark" if cls.dark else "light"
        return cls.palette()

    @classmethod
    def next_label(cls) -> str:
        """切换后即将生效的主题显示名，供标题栏按钮 tooltip 提示。"""
        nxt = cls.dark_theme if not cls.dark else cls.light_theme
        return THEME_NAMES.get(nxt, nxt)


# 分类配色：保留用于旧数据兼容、悬浮框淡染与分类颜色选择。
# 新版卡片图标底板已统一走「纸色小方片 + 墨线符号」，不再使用这里的渐变。
CATEGORY_TINTS: dict[str, tuple[str, str, str]] = {
    "blue": ("#4E9AF5", "#3B82F0", "#2B6BD8"),
    "indigo": ("#7B8BF0", "#6366E8", "#4C50C9"),
    "violet": ("#A78BFA", "#8B6FE0", "#6D50C0"),
    "teal": ("#4FC3B5", "#2FA89A", "#22887C"),
    "amber": ("#F5B74E", "#EC9F2D", "#C98218"),
    "orange": ("#F5A15B", "#EE8740", "#C96A26"),
    "green": ("#5FC37A", "#44A860", "#2F8A4A"),
    "cyan": ("#4EC3E0", "#2FA8C9", "#1F86A8"),
    "slate": ("#9AA6B2", "#7C8894", "#5F6A76"),
    "rose": ("#EE8FB0", "#E2769A", "#C25A80"),
}

COLOR_NAMES = list(CATEGORY_TINTS.keys())

CATEGORY_ICONS = [
    "star", "flask", "edit", "chart", "book", "book-open", "code", "bolt",
    "wrench", "grid", "info", "folder", "monitor", "network", "heart",
    "chip", "gear", "refresh", "layers", "atom",
]

# 图标与配色的中文名（选择器等界面直接使用）
GLYPH_NAMES: dict[str, str] = {
    "star": "星标", "flask": "实验", "edit": "编辑", "chart": "图表",
    "book": "书籍", "book-open": "文献", "code": "代码", "bolt": "效率",
    "wrench": "修理",
    "grid": "网格", "info": "信息", "folder": "文件夹", "monitor": "显示",
    "network": "网络", "heart": "收藏", "chip": "芯片", "gear": "设置",
    "refresh": "同步", "layers": "图层", "atom": "科研",
    "tower": "主机", "gpu": "显卡", "drive": "硬盘", "sound": "声音",
    "battery": "电池", "clock": "时钟",
}

COLOR_NAMES_ZH: dict[str, str] = {
    "blue": "蓝色", "indigo": "靛蓝", "violet": "紫色", "teal": "青绿",
    "amber": "琥珀", "orange": "橙色", "green": "绿色", "cyan": "天青",
    "slate": "石墨", "rose": "玫红",
}


def tint_for(color_name: str) -> tuple[str, str, str]:
    return CATEGORY_TINTS.get(color_name, CATEGORY_TINTS["blue"])


def themed_tint(color_name: str) -> tuple[str, str, str]:
    """分类色块跟主题走：保留分类色相，压一点饱和、混一点当前底色。

    原来的高饱和蓝/绿块是浅色主题的“macOS 设置”味道；到了黄鼹鼠的纸底
    或暗鼹鼠的墨绿里，会像从另一套 UI 里抠出来的。这里只动图标底板，
    不改分类本身的主色（导航小图标仍用主题墨色/强调色）。
    """
    palette = Theme.palette()
    surface = QColor(palette.surface)
    mix = 0.26 if not Theme.dark else 0.22
    result = []
    for value in tint_for(color_name):
        color = QColor(value)
        hue, sat, light, alpha = color.getHslF()
        color.setHslF(hue, min(sat, 0.66), light, alpha)
        mixed = QColor.fromRgbF(
            color.redF() * (1 - mix) + surface.redF() * mix,
            color.greenF() * (1 - mix) + surface.greenF() * mix,
            color.blueF() * (1 - mix) + surface.blueF() * mix,
        )
        result.append(mixed.name())
    return result[0], result[1], result[2]


# ---------------------------------------------------------------------------
# 高 DPI：所有位图按设备像素比生成，避免 Windows 缩放屏上发糊
# ---------------------------------------------------------------------------


def device_pixel_ratio() -> float:
    """返回当前窗口所在屏幕的设备像素比（100% 缩放时为 1）。

    注意：QApplication.devicePixelRatio() 在部分多屏/高缩放环境下会返回
    异常的全局值（实测 1.25 缩放的屏幕上返回 3.0），会让位图请求尺寸与
    实际绘制尺寸对不上，所以这里以焦点窗口/主屏的屏幕 DPR 为准。
    """
    app = QGuiApplication.instance()
    if app is None:
        return 1.0
    window = app.focusWindow()
    screen = window.screen() if window is not None else None
    if screen is None:
        screen = app.primaryScreen()
    return max(1.0, float(screen.devicePixelRatio())) if screen else 1.0


def hidpi_pixmap(source: QPixmap, logical_size: int) -> QPixmap:
    """把任意位图按逻辑尺寸转成 DPR 感知的清晰位图。"""
    if source.isNull():
        return QPixmap()
    dpr = device_pixel_ratio()
    target = max(1, int(round(logical_size * dpr)))
    scaled = source.scaled(target, target, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    scaled.setDevicePixelRatio(dpr)
    return scaled


def icon_pixmap(icon: QIcon, logical_size: int) -> QPixmap:
    """从 QIcon 取出按 DPR 渲染的位图。"""
    dpr = device_pixel_ratio()
    target = max(1, int(round(logical_size * dpr)))
    pixmap = icon.pixmap(target, target)
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


def icon_from_file(path: str, logical_size: int) -> QIcon:
    """从图片文件生成 DPR 感知图标。"""
    return QIcon(hidpi_pixmap(QPixmap(path), logical_size))


def looks_like_image_path(value: str) -> bool:
    """图标值既支持内置名称，也支持本地图片路径。"""
    lowered = value.lower()
    return (
        lowered.endswith((".png", ".jpg", ".jpeg", ".bmp", ".ico", ".svg", ".webp"))
        or "/" in value
        or "\\" in value
        or (len(value) > 2 and value[1] == ":")
    )


def resolve_icon_value(value: str) -> tuple[str, str]:
    """把图标字段解析为 (类型, 内容)。兼容旧数据。"""
    if value.startswith("file:"):
        return "file", value[5:]
    if value.startswith("glyph:"):
        return "glyph", value[6:]
    if value == "@exe":
        return "exe", ""
    if looks_like_image_path(value):
        return "file", value
    return "glyph", value or "grid"


def category_small_icon(value: str, logical_size: int, color: str) -> QIcon:
    """侧边栏分类图标：内置矢量名或自定义图片。"""
    kind, content = resolve_icon_value(value)
    if kind == "file" and content:
        icon = icon_from_file(content, logical_size)
        if not icon.isNull():
            return icon
    return solid_icon(content, logical_size, color)


def category_tile_pixmap(value: str, color_name: str, logical_size: int) -> QPixmap:
    """卡片图标底板：内置渐变矢量或自定义图片。"""
    kind, content = resolve_icon_value(value)
    if kind == "file" and content:
        pixmap = QPixmap(content, "PNG,ICO,QOI")
        if not pixmap.isNull():
            return hidpi_pixmap(pixmap, logical_size)
    return category_icon_pixmap(content, color_name, logical_size)


def style_control(widget, role: str = "secondary", *, kind: str = "button") -> None:
    """Apply semantic, theme-reactive control roles without forgetting focus/hover."""
    if getattr(widget, "_design_role", None) == role:
        return
    widget._design_role = role
    widget.setProperty("designRole", role)
    widget.setProperty("designKind", kind)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


def app_font(size: float, bold: bool = False) -> QFont:
    """Global type token with scale, usable as body, heading or a compact label."""
    font = QFont()
    font.setPixelSize(Theme.px(size))
    font.setWeight(QFont.DemiBold if bold else QFont.Normal)
    return font


def stylesheet() -> str:
    """生成整个应用的 QSS。精密中性色阶 + 克制的材质层次。"""
    p = Theme.palette()
    c = p.control_colors()
    r = RADIUS["control"]
    h = CONTROL["height"]

    def _luminance(value: str) -> float:
        color = QColor(value)

        def linear(channel: int) -> float:
            level = channel / 255.0
            return level / 12.92 if level <= 0.04045 else ((level + 0.055) / 1.055) ** 2.4

        return (
            0.2126 * linear(color.red())
            + 0.7152 * linear(color.green())
            + 0.0722 * linear(color.blue())
        )

    # 主按钮上的焦点环必须同时在填充色和窗口底色上清晰：深色主题用白环，
    # 浅色主题用深环（主题主色都足够亮，深环对比度 >= 4.4:1）。
    primary_ring = "#FFFFFF" if Theme.dark or _luminance(c["primary"]) < 0.12 else "#121212"
    font_stack = (
        '"SF Pro Display", "SF Pro Text", -apple-system, "Segoe UI", '
        '"PingFang SC", "Microsoft YaHei", sans-serif'
    )
    return f"""
    * {{
        font-family: {font_stack};
        font-size: {Theme.px(13)}px;
        color: {p.text};
        outline: none;
    }}

    /* 常驻文字走字号档位：切档时只重刷样式表即可，不必重建窗口。 */
    QLabel#brandTitle {{ font-size: {Theme.px(15)}px; font-weight: 600; }}
    QLabel#brandSubtitle {{ font-size: {Theme.px(10)}px; }}
    QLabel#sectionLabel {{ font-size: {Theme.px(10)}px; font-weight: 600; }}
    ClickableLabel#footerLabel {{ font-size: {Theme.px(10)}px; }}
    QLabel#headerTitle {{ font-size: {Theme.px(28)}px; font-weight: 700; }}
    QLabel#headerSubtitle {{ font-size: {Theme.px(12)}px; }}
    QLabel#countLabel {{ font-size: {Theme.px(12)}px; font-weight: 600; }}

    QWidget#outer {{ background: transparent; }}

    QFrame#container {{
        background: {p.window};
        border: 1px solid {p.border};
        border-radius: 12px;
    }}

    QFrame#sidebar {{
        background: {p.sidebar};
        border: none;
        border-top-left-radius: 11px;
        border-bottom-left-radius: 11px;
    }}

    /* 内容页叠在 #container 上：不要再铺一层直角底色，否则会盖掉右下圆角。 */
    QWidget#content {{ background: transparent; }}

    QLineEdit#search {{
        background: {p.surface};
        border: 1px solid {p.border};
        border-radius: 8px;
        padding: 7px 30px 7px 34px;
        min-height: 20px;
        color: {p.text};
        selection-background-color: {c['primary']};
        selection-color: {p.accent_text};
    }}
    QLineEdit#search:focus {{ border: 2px solid {p.accent}; padding: 6px 29px 6px 33px; }}
    QLineEdit#search::placeholder {{ color: {p.text_tertiary}; }}

    QScrollArea {{ background: transparent; border: none; }}
    QScrollArea > QWidget > QWidget {{ background: transparent; }}
    QScrollBar:vertical {{
        background: {p.scroll_track or p.surface_alt};
        border: none; width: 14px; margin: 3px 2px 3px 1px; border-radius: 7px;
    }}
    QScrollBar::handle:vertical {{
        background: {p.scroll_handle}; border: none; border-radius: 7px; min-height: 36px;
    }}
    QScrollBar::handle:vertical:hover, QScrollBar::handle:vertical:pressed {{ background: {p.text_secondary}; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
    QScrollBar:horizontal {{
        height: 14px; background: {p.scroll_track or p.surface_alt};
        border: none; margin: 1px 3px 2px 3px; border-radius: 7px;
    }}
    QScrollBar::handle:horizontal {{
        background: {p.scroll_handle}; border: none; border-radius: 7px; min-width: 36px;
    }}
    QScrollBar::handle:horizontal:hover, QScrollBar::handle:horizontal:pressed {{ background: {p.text_secondary}; }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
    QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}

    QPushButton {{
        background: {c['secondary']}; border: {CONTROL['border']}px solid {p.border};
        border-radius: {r}px; padding: 0 {CONTROL['padding']}px;
        color: {c['secondary_fg']}; font-size: {Theme.px(TYPE['label'])}px; font-weight: 500;
        min-height: {h - 2 * CONTROL['border']}px; outline: none;
    }}
    QPushButton:hover {{ background: {p.surface}; border-color: {p.accent}; }}
    QPushButton:pressed {{ background: {c['soft']}; border-color: {p.accent}; }}
    QPushButton:disabled {{ background: {c['disabled']}; color: {c['disabled_fg']}; border-color: {p.border}; }}
    QPushButton[designRole="primary"] {{ background: {c['primary']}; color: {c['primary_fg']}; border-color: {c['primary']}; font-weight: 600; }}
    QPushButton[designRole="primary"]:hover {{ background: {c['hover']}; border-color: {c['hover']}; }}
    QPushButton[designRole="primary"]:pressed {{ background: {c['pressed']}; border-color: {c['pressed']}; }}
    QPushButton[designRole="soft"] {{ background: {c['soft']}; border-color: transparent; color: {c['soft_fg']}; font-weight: 600; }}
    QPushButton[designRole="soft"]:hover {{ background: {c['soft']}; border-color: {p.accent}; }}
    QPushButton[designRole="quiet"] {{ background: transparent; border-color: transparent; color: {c['quiet_fg']}; }}
    QPushButton[designRole="quiet"]:hover {{ background: {p.surface_selected}; color: {p.text}; }}
    QPushButton[designRole="danger"] {{ color: {p.danger}; background: transparent; }}
    QPushButton[designRole="danger"]:hover {{ background: {p.danger_soft}; border-color: {p.danger}; }}
    QPushButton:focus {{ border: 2px solid {p.focus}; padding: 0 {CONTROL['padding'] - 1}px; }}
    QPushButton[designRole="primary"]:focus {{ border: 2px solid {primary_ring}; padding: 0 {CONTROL['padding'] - 1}px; }}
    QPushButton[designRole="soft"]:focus {{ border: 2px solid {p.focus}; padding: 0 {CONTROL['padding'] - 1}px; }}
    QPushButton:disabled:focus {{ border-color: {p.border}; }}
    QPushButton[designRole="icon"] {{ background: transparent; border-color: transparent; padding: 0; min-width: {CONTROL['compact']}px; }}
    QPushButton[designRole="icon"]:hover {{ background: {p.surface_selected}; }}
    QPushButton#link {{ background: transparent; border-color: transparent; color: {p.accent}; padding: 0 {CONTROL['gap']}px; }}
    QPushButton#link:hover {{ background: {p.accent_soft}; }}
    QPushButton#windowButton {{ background: transparent; border-color: transparent; border-radius: {RADIUS['inner']}px; padding: 0; }}
    QPushButton#windowButton:hover {{ background: {p.window_btn_hover}; }}
    QPushButton#windowButton[close="true"]:hover {{ background: #C42B23; color: #FFFFFF; }}
    QPushButton[designRole="ghost"] {{ background: transparent; border-color: {p.border}; color: {p.text_secondary}; }}
    QPushButton[designRole="ghost"]:hover {{ background: {p.surface_hover}; color: {p.text}; border-color: {p.accent}; }}
    QPushButton[designRole="primary"]:disabled,
    QPushButton[designRole="soft"]:disabled,
    QPushButton[designRole="ghost"]:disabled,
    QPushButton[designRole="quiet"]:disabled,
    QPushButton[designRole="danger"]:disabled {{
        background: {c['disabled']}; color: {c['disabled_fg']}; border-color: {p.border};
    }}

    QFrame#customBanner {{
        background: {p.surface};
        border: 1px solid {p.border};
        border-left: 3px solid {p.accent};
        border-radius: 11px;
    }}
    QFrame#customBanner[dragState="ready"] {{
        background: {p.surface_selected}; border: 1px solid {p.accent};
    }}
    QFrame#customBanner[dragState="done"] {{
        background: {p.surface_selected}; border: 1px solid {p.accent};
    }}
    QFrame#customBanner[dragState="done"] QLabel#customBannerTag {{
        color: {p.accent_on_soft}; background: {p.accent_soft};
    }}
    QLabel#customBannerIcon {{
        background: {p.accent_soft}; color: {p.accent_on_soft};
        border: none; border-radius: 9px;
    }}
    QLabel#customBannerHint {{ color: {p.text_secondary}; background: transparent; }}
    QLabel#customBannerTag {{
        color: {p.accent_on_soft}; background: {p.accent_soft};
        border: none; border-radius: 5px; padding: 1px 6px; font-weight: 600;
    }}
    QFrame#emptyState {{ background: transparent; border: none; }}
    QFrame#emptyCard {{
        background: {p.surface}; border: 1px solid {p.border}; border-radius: 14px;
    }}
    QLabel#emptyIcon {{
        background: {p.accent_soft}; color: {p.accent_on_soft or p.accent};
        border: none; border-radius: 22px;
    }}
    QLabel#emptyTitle {{ color: {p.text}; font-size: {Theme.px(17)}px; font-weight: 600; }}
    QLabel#emptyHint {{ color: {p.text_secondary}; font-size: {Theme.px(12)}px; }}
    QToolTip {{
        background: {p.surface}; color: {p.text}; border: 1px solid {p.border};
        padding: 5px 7px;
    }}

    QMenu {{
        background: {p.surface}; border: 1px solid {p.border};
        border-radius: 9px; padding: 6px;
    }}
    QMenu::item {{ padding: 7px 26px 7px 12px; border-radius: 5px; }}
    QMenu::item:selected {{ background: {c['primary']}; color: {p.accent_text}; }}
    QMenu::separator {{ height: 1px; background: {p.separator}; margin: 5px 8px; }}

    QDialog {{ background: {p.window}; }}
    QLabel#fieldLabel {{ font-size: {Theme.px(11)}px; color: {p.text_secondary}; font-weight: 600; }}
    QLineEdit#field {{
        background: {p.surface}; border: 1px solid {p.border};
        border-radius: 7px; padding: 8px 11px; color: {p.text};
    }}
    QLineEdit#field:focus {{ border: 2px solid {p.accent}; padding: 7px 10px; }}
    QCheckBox {{ color: {p.text_secondary}; spacing: 8px; }}
    QCheckBox::indicator {{
        width: 14px; height: 14px; background: {p.surface};
        border: 1px solid {p.border}; border-radius: 4px;
    }}
    QCheckBox::indicator:hover {{ border: 1px solid {p.accent}; }}
    QCheckBox::indicator:checked {{ background: {c['primary']}; border: 1px solid {c['primary']}; }}
    QCheckBox::indicator:disabled {{ background: {p.surface_alt}; }}
    QComboBox QAbstractItemView {{
        background: {p.surface}; color: {p.text}; border: 1px solid {p.border};
        selection-background-color: {p.accent_soft}; selection-color: {p.text};
        outline: none;
    }}
    QPlainTextEdit#field {{
        background: {p.surface}; border: 1px solid {p.border}; color: {p.text};
        border-radius: 8px; padding: 7px 9px;
    }}
    QPlainTextEdit#field:focus {{ border: 1px solid {p.accent}; }}
    QFrame#settingsCard {{
        background: {p.surface}; border: 1px solid {p.border}; border-radius: 12px;
    }}
    QFrame#sectionEntry {{
        background: {p.surface}; border: 1px solid {p.border}; border-radius: 13px;
    }}
    QFrame#sectionEntry[dragOver="true"] {{
        background: {p.surface_hover}; border: 1px solid {p.accent};
    }}
    QComboBox#field {{
        background: {p.surface}; border: 1px solid {p.border};
        border-radius: 7px; padding: 7px 11px; min-height: 31px; color: {p.text};
    }}
    QComboBox#field:focus {{ border: 2px solid {p.accent}; }}
    """


# ---------------------------------------------------------------------------
# 矢量图标：统一走 ink_icons 的现代艺术馆线性体系（旧版彩色渐变与实心剪影全部退役）
# ---------------------------------------------------------------------------


def glyph_icon(name: str, size: int = 20, color: str | None = None) -> QIcon:
    tint = color or Theme.palette().text_secondary
    return QIcon(render_icon_pixmap(name, size, tint, device_pixel_ratio()))


def solid_icon(name: str, size: int = 20, color: str | None = None) -> QIcon:
    """兼容旧调用名：侧栏分类小图标现在与全界面共用同一套细线图标。"""
    return glyph_icon(name, size, color)


def category_icon_pixmap(icon_name: str, color_name: str, size: int) -> QPixmap:
    """卡片图标：纸色小方片 + 发丝边框 + 墨线图形。

    `color_name` 保留在签名里兼容旧调用与数据；新版不再按分类上高饱和色，
    所有分类统一走主题墨色，随四套主题自动切换。
    """
    p = Theme.palette()
    return render_tile_pixmap(
        icon_name,
        size,
        p.surface_alt,
        p.border,
        p.text,
        device_pixel_ratio(),
    )


_ASSETS = Path(__file__).resolve().parent.parent / "assets"

# 内置 logo 注册表：key 是持久化到 state.json 的值，value 是 (文件名, 中文名)。
LOGO_SOURCES: dict[str, tuple[str, str]] = {
    "default": ("logo.png", "经典黄鼹鼠"),
    "retro": ("logo_retro.png", "复古终端"),
}


def logo_name(key: str) -> str:
    """把任意值规整为合法的 logo key，非法值回退 default。"""
    return key if key in LOGO_SOURCES else "default"


def _logo_pixmap(pixel_size: int, logo_key: str = "default") -> QPixmap | None:
    """读取指定 logo，失败时返回 None（走矢量兜底）。"""
    filename, _name = LOGO_SOURCES.get(logo_name(logo_key), LOGO_SOURCES["default"])
    logo_path = _ASSETS / filename
    if not logo_path.exists():
        return None
    source = QPixmap(str(logo_path))
    if source.isNull():
        return None
    # 居中放到正方形画布上
    side = max(source.width(), source.height())
    canvas = QPixmap(side, side)
    canvas.fill(Qt.transparent)
    painter = QPainter(canvas)
    painter.drawPixmap(
        (side - source.width()) // 2,
        (side - source.height()) // 2,
        source,
    )
    painter.end()

    # 圆角裁切（应用图标质感）
    rounded = QPixmap(pixel_size, pixel_size)
    rounded.fill(Qt.transparent)
    painter = QPainter(rounded)
    painter.setRenderHint(QPainter.Antialiasing, True)
    tile = QPainterPath()
    tile.addRoundedRect(QRectF(0, 0, pixel_size, pixel_size), pixel_size * 0.24, pixel_size * 0.24)
    painter.setClipPath(tile)
    painter.drawPixmap(
        QRectF(0, 0, pixel_size, pixel_size).toRect(),
        canvas,
    )
    # 内边缘高光
    edge = QColor("#FFFFFF")
    edge.setAlpha(60)
    painter.setPen(QPen(edge, pixel_size * 0.02))
    painter.setBrush(Qt.NoBrush)
    painter.drawPath(tile)
    painter.end()
    return rounded


def app_icon(size: int = 40) -> QPixmap:
    """应用图标：优先使用当前选中的 logo（Theme.logo），缺失时用矢量兜底。"""
    dpr = device_pixel_ratio()
    pixel_size = max(1, int(round(size * dpr)))
    logo = _logo_pixmap(pixel_size, Theme.logo)
    if logo is not None:
        logo.setDevicePixelRatio(dpr)
        return logo

    pixmap = QPixmap(pixel_size * 2, pixel_size * 2)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.scale(2, 2)

    rect = QRectF(0, 0, pixel_size, pixel_size)
    radius = pixel_size * 0.235
    tile = QPainterPath()
    tile.addRoundedRect(rect, radius, radius)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QBrush(QColor("#0071E3")))
    painter.drawPath(tile)

    painter.save()
    painter.setClipPath(tile)
    gloss = QRadialGradient(
        pixel_size * 0.32, pixel_size * 0.26, pixel_size * 0.06,
        pixel_size * 0.5, pixel_size * 0.5, pixel_size * 0.8,
    )
    gloss.setColorAt(0, QColor("#6FB6FA"))
    gloss.setColorAt(0.6, QColor("#0071E3"))
    gloss.setColorAt(1, QColor("#0062C4"))
    painter.setBrush(QBrush(gloss))
    painter.drawRect(rect)
    edge = QColor("#FFFFFF")
    edge.setAlpha(52)
    painter.setPen(QPen(edge, 0.8))
    painter.drawLine(radius * 0.6, 0.55, pixel_size - radius * 0.6, 0.55)
    painter.restore()

    font = QFont("PingFang SC", int(pixel_size * 0.46))
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(QColor("#FFFFFF"))
    painter.drawText(rect, Qt.AlignCenter, "黄")
    painter.end()
    scaled = pixmap.scaled(pixel_size, pixel_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    scaled.setDevicePixelRatio(dpr)
    return scaled
