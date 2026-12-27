"""屏幕小精灵：黄鼹鼠的六段成长（20×20 像素网格）。

造型按手绘绘本质感来做：圆滚滚的金黄色小鼹鼠，奶油色椭圆肚皮、深棕色小鼻子、
小圆眼、短胡须，头顶一株嫩芽。六个阶段只改变身体比例、嫩芽、表情、动作和配饰：
数码蛋（圆团子 + 芽尖）、幼年期（站立 + 两片小叶）、成长期（大叶 + 棕色布背包）、
成熟期（圆框眼镜 + 深绿打开的书）、完全体（橄榄绿小披风 + 金色圆扣）、
究极体（更宽更长的披风、饱满叶片、柔和金色光晕）。

只依赖 QPainter 与 agent_art 的文字/场景助手，不引位图资源。像素格统一 20×20，
主体居中、四周留出空白，缩小后仍靠轮廓与配饰区分阶段。
"""

from __future__ import annotations

import math
from typing import Any, Dict, Sequence, Tuple

from PySide6.QtCore import QRectF, Qt
from functools import lru_cache

from PySide6.QtGui import QColor, QImage, QPainter, QPen, QRadialGradient

from . import agent_art as art

_GRID = 20

# 温暖低饱和的绘本配色；本体不用渐变，只靠少量亮/暗色块做手绘纹理（六阶光晕在屏幕层单独铺）。
_PALETTE: Dict[str, QColor] = {
    "o": QColor("#4A3323"),  # 深棕不规则轮廓 / 鼻子阴影
    "b": QColor("#D9A354"),  # 金黄色主体
    "h": QColor("#EAC070"),  # 主体亮部
    "s": QColor("#B57F3C"),  # 主体暗部
    "c": QColor("#F7E5BF"),  # 奶油色肚皮
    "d": QColor("#E8D2A8"),  # 肚皮柔暗部
    "e": QColor("#33231A"),  # 小圆眼
    "w": QColor("#FFF9E8"),  # 眼睛高光
    "n": QColor("#553726"),  # 深棕小鼻子
    "p": QColor("#E4A97F"),  # 淡淡的腮红
    "g": QColor("#8A9C58"),  # 叶片
    "l": QColor("#B4C279"),  # 叶片亮部
    "k": QColor("#946B47"),  # 棕色布背包
    "q": QColor("#6A4730"),  # 小脚 / 背包缝线
    "v": QColor("#4E6545"),  # 深绿书皮
    "u": QColor("#F3E5C3"),  # 书页
    "m": QColor("#D5C39C"),  # 书页文字线
    "a": QColor("#5D6840"),  # 橄榄绿披风
    "z": QColor("#495233"),  # 披风折痕
    "y": QColor("#D6A23E"),  # 金色圆扣
    "x": QColor("#F2CD78"),  # 金扣高光
    "L": QColor("#F1E0A8"),  # 光晕亮部
    "G": QColor("#D9BC72"),  # 光晕金部
    "R": QColor("#F7E9BF"),  # 小星光
    "C": QColor("#C46E4F"),  # 小围巾 / 暖色配饰
    "T": QColor("#E7A57E"),  # 围巾亮部
}

_TEXT = QColor("#FFF3D6")
_SUBTEXT = QColor("#D9CBA8")
_BAR_BG = QColor("#2A2118")
_BAR_FILL = QColor("#E3B85C")
_BAR_FILL_MAX = QColor("#EFCF7A")


class _Canvas:
    """20×20 像素画布：solid 记录主体轮廓，描边只加在主体外侧。"""

    def __init__(self) -> None:
        self.cells = [["."] * _GRID for _ in range(_GRID)]
        self.solid = [[False] * _GRID for _ in range(_GRID)]

    @staticmethod
    def inside(x: int, y: int) -> bool:
        return 0 <= x < _GRID and 0 <= y < _GRID

    def put(self, x: int, y: int, ch: str, solid: bool | None = None) -> None:
        if not self.inside(x, y):
            return
        self.cells[y][x] = ch
        if solid is not None:
            self.solid[y][x] = solid

    def rect(self, x0: int, y0: int, x1: int, y1: int, ch: str, solid: bool = True) -> None:
        for y in range(min(y0, y1), max(y0, y1) + 1):
            for x in range(min(x0, x1), max(x0, x1) + 1):
                self.put(x, y, ch, solid)

    def ellipse(self, cx: float, cy: float, rx: float, ry: float, ch: str, solid: bool = True) -> None:
        for y in range(_GRID):
            for x in range(_GRID):
                dx = (x + 0.5 - cx) / rx
                dy = (y + 0.5 - cy) / ry
                if dx * dx + dy * dy <= 1.0:
                    self.put(x, y, ch, solid)

    def trace_outline(self, ch: str = "o") -> None:
        """给所有主体外沿补一格深棕描边；对内不影响已画细节。"""
        edge: list[Tuple[int, int]] = []
        for y in range(_GRID):
            for x in range(_GRID):
                if self.solid[y][x]:
                    continue
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = x + dx, y + dy
                    if self.inside(nx, ny) and self.solid[ny][nx]:
                        edge.append((x, y))
                        break
        for x, y in edge:
            self.cells[y][x] = ch


def _put_under(c: _Canvas, x: int, y: int, ch: str, under: Sequence[str]) -> None:
    if c.inside(x, y) and c.cells[y][x] in under:
        c.cells[y][x] = ch


def _add_sprout(c: _Canvas, level: int, sway: int = 0) -> None:
    """头顶嫩芽：一阶只有刚冒出的芽尖，其余是左右分开的两片小叶。

    sway 是 -1/0/1 的小幅摆动：根茎固定在头顶，叶片随风向轻摆。
    """
    sway = max(-1, min(1, int(sway)))
    if level <= 1:
        c.rect(9 + sway, 4, 10 + sway, 5, "g")
        return
    c.rect(9, 4, 10, 5, "g")
    if level == 2:
        c.rect(6 + sway, 3, 7 + sway, 3, "g")
        c.rect(7 + sway, 4, 8 + sway, 4, "g")
        c.rect(12 + sway, 3, 13 + sway, 3, "g")
        c.rect(11 + sway, 4, 12 + sway, 4, "g")
    elif level in (3, 4):
        c.rect(5 + sway, 3, 7 + sway, 3, "g")
        c.rect(6 + sway, 4, 8 + sway, 4, "g")
        c.rect(12 + sway, 3, 14 + sway, 3, "g")
        c.rect(11 + sway, 4, 13 + sway, 4, "g")
    elif level == 5:
        c.rect(4 + sway, 3, 7 + sway, 3, "g")
        c.rect(5 + sway, 4, 8 + sway, 4, "g")
        c.rect(12 + sway, 3, 15 + sway, 3, "g")
        c.rect(11 + sway, 4, 14 + sway, 4, "g")
    else:
        c.rect(4 + sway, 3, 7 + sway, 3, "g")
        c.rect(4 + sway, 4, 8 + sway, 4, "g")
        c.rect(12 + sway, 3, 15 + sway, 3, "g")
        c.rect(11 + sway, 4, 15 + sway, 4, "g")


def _leaf_highlights(c: _Canvas, level: int, sway: int = 0) -> None:
    sway = max(-1, min(1, int(sway)))
    left_x = {2: 6, 3: 5, 4: 5, 5: 4, 6: 4}.get(level, 6)
    for x in (left_x + sway, 19 - left_x + sway):
        _put_under(c, x, 3, "l", ("g",))
    if level >= 5:
        _put_under(c, left_x + 1 + sway, 3, "l", ("g",))
        _put_under(c, 19 - left_x - 1 + sway, 3, "l", ("g",))


def _add_body(c: _Canvas) -> None:
    c.ellipse(10.0, 11.4, 5.6, 4.0, "b")
    c.ellipse(10.0, 8.8, 4.4, 3.2, "b")


def _add_feet(c: _Canvas) -> None:
    for cx in (6.6, 13.4):
        c.ellipse(cx, 15.8, 1.5, 1.0, "q")


def _add_arms_open(c: _Canvas, flap: int = 0) -> None:
    """二阶张开的双臂，flap 在 -1..1 间像小鸟翅膀一样上下拍。"""
    flap = max(-1, min(1, int(flap)))
    cy = 9.9 + flap * 0.9
    spread = 0.3 if flap < 0 else 0.0
    c.ellipse(4.0 - spread, cy, 1.3, 1.2, "b")
    c.ellipse(16.0 + spread, cy, 1.3, 1.2, "b")


def _add_arm_raised(c: _Canvas, wave: int = 0) -> None:
    """三阶举起的小手，wave 在 -1..1 间上下摆动。"""
    wave = max(-1, min(1, int(wave)))
    c.ellipse(4.0 - (0.5 if wave > 0 else 0.0), 8.8 - wave * 1.0, 1.3, 1.4, "b")


def _add_backpack(c: _Canvas, bounce: int = 0) -> None:
    """三阶的棕色布背包，从右肩后露出的方形小包，深色边和翻盖不似耳朵。"""
    bounce = max(-1, min(0, int(bounce)))
    top = 10 + bounce
    c.rect(15, top, 16, top + 3, "k")
    c.put(16, top, "q", True)
    for y in range(top + 1, top + 4):
        c.put(15, y, "q", True)


def _add_cape_back(c: _Canvas, level: int, flutter: int = 0) -> None:
    """五/六阶披风在身体后面的那层；六阶更宽、更长，flutter 带动下摆。"""
    flutter = max(-1, min(1, int(flutter)))
    if level == 5:
        for x, y in ((4, 14), (5, 14)):
            c.put(x, y, "a", True)
            c.put(19 - x, y, "a", True)
        if flutter:
            # 下摆随风多出一格：正风偏外侧，逆风偏内侧，形成轻轻飘动。
            x_a, x_b = (4, 15) if flutter > 0 else (5, 14)
            c.put(x_a, 15, "a", True)
            c.put(x_b, 15, "a", True)
        return
    rows = [
        (10, range(4, 8)),
        (11, range(3, 8)),
        (12, range(3, 8)),
        (13, range(3, 7)),
        (14, range(3, 7)),
        (15, range(4, 7)),
        (16, range(4, 6)),
    ]
    if flutter > 0:
        rows[-2] = (15, range(4, 8))
        rows[-1] = (16, range(4, 8))
    elif flutter < 0:
        rows[-2] = (15, range(3, 7))
        rows[-1] = (16, range(4, 6))
    for y, xs in rows:
        for x in xs:
            c.put(x, y, "a", True)
            c.put(19 - x, y, "a", True)


def _shade_body(c: _Canvas) -> None:
    for x, y in ((7, 6), (8, 6), (6, 7)):
        _put_under(c, x, y, "h", ("b",))
    for x, y in ((13, 13), (13, 14), (14, 13), (12, 14)):
        _put_under(c, x, y, "s", ("b",))


def _draw_belly(c: _Canvas, level: int) -> None:
    if level <= 1:
        cx, cy, rx, ry = 10.0, 12.5, 2.7, 1.5
    else:
        cx, cy, rx, ry = 10.0, 12.9, 3.2, 2.1
    for y in range(_GRID):
        if level <= 1 and y < 11:
            continue
        for x in range(_GRID):
            if c.cells[y][x] not in ("b", "h", "s"):
                continue
            dx = (x + 0.5 - cx) / rx
            dy = (y + 0.5 - cy) / ry
            if dx * dx + dy * dy <= 1.0:
                c.cells[y][x] = "c"
    if level <= 1:
        for x, y in ((10, 13), (11, 13)):
            _put_under(c, x, y, "d", ("c",))
    else:
        for x, y in ((11, 14), (12, 14)):
            _put_under(c, x, y, "d", ("c",))


def _draw_face(
    c: _Canvas,
    level: int,
    blink: bool,
    mood: str = "normal",
    look: int = 0,
    wink_side: int = 1,
) -> None:
    """画五官；mood 支持 normal / happy / wink，look 让目光左右张望。"""
    look = max(-1, min(1, int(look)))
    happy = mood == "happy"
    left_closed = blink or happy or (mood == "wink" and wink_side < 0)
    right_closed = blink or happy or (mood == "wink" and wink_side > 0)
    if level <= 1:
        if left_closed:
            c.put(6 + look, 9, "o")
            c.put(7 + look, 9, "o")
        else:
            c.put(7 + look, 9, "e")
        if right_closed:
            c.put(12 + look, 9, "o")
            c.put(13 + look, 9, "o")
        else:
            c.put(12 + look, 9, "e")
        c.put(9, 10, "n")
        c.put(10, 10, "n")
        if happy:
            # 开心时张开小嘴：嘴角上扬成一弯 U 形
            c.put(8, 11, "o")
            c.put(11, 11, "o")
            c.put(9, 12, "o")
            c.put(10, 12, "o")
        else:
            c.put(9, 11, "o")
            c.put(10, 11, "o")
        c.put(5, 10, "p")
        c.put(14, 10, "p")
        if happy:
            _put_under(c, 4, 10, "p", ("b", "h", "s"))
            _put_under(c, 15, 10, "p", ("b", "h", "s"))
        # 极短的胡须：一阶只留两粒
        c.put(2, 10, "o")
        c.put(17, 10, "o")
        return

    if left_closed:
        c.put(6 + look, 9, "o")
        c.put(7 + look, 9, "o")
    else:
        c.put(7 + look, 9, "e")
    if right_closed:
        c.put(12 + look, 9, "o")
        c.put(13 + look, 9, "o")
    else:
        c.put(12 + look, 9, "e")
    c.put(9, 9, "n")
    c.put(10, 9, "n")
    if happy:
        c.put(8, 10, "o")
        c.put(11, 10, "o")
        c.put(9, 11, "o")
        c.put(10, 11, "o")
    else:
        c.put(9, 10, "o")
        c.put(10, 10, "o")
    c.put(5, 10, "p")
    c.put(14, 10, "p")
    if happy:
        _put_under(c, 4, 10, "p", ("b", "h", "s"))
        _put_under(c, 15, 10, "p", ("b", "h", "s"))
    # 短胡须：两侧各一笔
    for x in (2, 3):
        c.put(x, 10, "o")
    for x in (16, 17):
        c.put(x, 10, "o")


def _draw_backpack_details(c: _Canvas, bounce: int = 0) -> None:
    bounce = max(-1, min(0, int(bounce)))
    _put_under(c, 16, 12 + bounce, "q", ("k",))
    # 背包肩带从右肩斜过胸口，让“背着包”一眼能看出来
    for x, y in ((13, 11), (12, 12), (11, 13)):
        _put_under(c, x, y, "q", ("b", "h", "s", "c", "d"))


def _draw_glasses(c: _Canvas, glint: int = 0) -> None:
    """四阶的小圆框眼镜：两圈细框围住 1 像素小眼睛，中间一道鼻梁。"""
    for x, y in (
        (7, 7), (6, 8), (8, 8), (6, 9), (8, 9), (7, 10),
        (12, 7), (11, 8), (13, 8), (11, 9), (13, 9), (12, 10),
        (9, 8), (10, 8),
    ):
        c.put(x, y, "o")
    if glint == 1:
        c.put(6, 8, "w")
        c.put(11, 8, "w")
    elif glint == 2:
        c.put(7, 7, "w")
        c.put(12, 7, "w")


def _draw_book(c: _Canvas, page: int = 0) -> None:
    """四阶捧着的深绿色打开的书；page=1/2/3 时翻开的一页轻轻飘动。"""
    c.rect(5, 11, 14, 15, "v", False)
    c.rect(6, 11, 13, 13, "u", False)
    c.rect(9, 11, 10, 13, "v", False)
    for x in (7, 8, 11, 12):
        if c.cells[12][x] == "u":
            c.cells[12][x] = "m"
    if page == 1:
        c.put(14, 11, "w")
        c.put(14, 12, "u")
    elif page == 2:
        c.put(12, 11, "w")
        c.put(12, 12, "u")
        c.put(11, 11, "u")
    elif page == 3:
        c.put(10, 11, "w")
        c.put(10, 12, "u")
    # 两只小爪子从左右按住书边
    for x, y in ((4, 12), (5, 12), (4, 13), (5, 13)):
        c.put(x, y, "b")
    for x, y in ((14, 12), (15, 12), (14, 13), (15, 13)):
        c.put(x, y, "b")
    c.put(4, 12, "h")
    c.put(15, 12, "h")


def _draw_cape(c: _Canvas, level: int, flutter: int = 0) -> None:
    """五阶小披风；六阶更宽、更长，并保留同一颗金扣。"""
    flutter = max(-1, min(1, int(flutter)))
    shoulder = (4, 5, 6, 7, 12, 13, 14, 15)
    if level == 5:
        shoulder = (4, 5, 6, 13, 14, 15)
        panels = [(x, y) for y in (12, 13) for x in (4, 5, 14, 15)]
        folds = [(5, 12), (14, 12)]
        if flutter > 0:
            panels += [(4, 14), (15, 14)]
            folds += [(5, 14), (14, 14)]
        elif flutter < 0:
            panels += [(5, 14), (14, 14)]
            folds += [(4, 14), (15, 14)]
    else:
        panels = [(x, y) for y in (12, 13) for x in (4, 5, 6, 13, 14, 15)]
        panels += [(x, 14) for x in (4, 5, 6, 13, 14, 15)]
        folds = [(6, 12), (6, 13), (13, 12), (13, 13), (5, 14), (14, 14)]
        if flutter > 0:
            panels += [(3, 14), (16, 14), (4, 15), (15, 15)]
            folds += [(5, 15), (14, 15)]
        elif flutter < 0:
            panels += [(6, 15), (13, 15)]
            folds += [(4, 14), (15, 14)]
    for x in shoulder:
        c.put(x, 11, "z")
    for x, y in panels:
        c.put(x, y, "a")
    for x, y in folds:
        if 0 <= x < _GRID and 0 <= y < _GRID and c.cells[y][x] == "a":
            c.put(x, y, "z")


def _draw_button(c: _Canvas) -> None:
    c.put(9, 12, "x")
    c.put(10, 12, "y")
    c.put(9, 13, "y")
    c.put(10, 13, "y")


def _draw_halo(c: _Canvas, phase: int = 0) -> None:
    """六阶的像素小星点；大范围的柔和金色光晕由屏幕层用半透明径向光铺。"""
    phase = int(phase) % 4
    star_sets = (
        ((2, 6), (16, 7), (3, 14), (15, 13)),
        ((2, 7), (16, 6), (3, 13), (15, 14)),
        ((3, 5), (17, 8), (2, 15), (16, 12)),
        ((2, 8), (16, 8), (3, 12), (15, 12)),
    )
    for index, (sx, sy) in enumerate(star_sets[phase]):
        # 两格小星点随相位明灭：隔一颗亮一颗，视觉上像在眨眼。
        if (phase + index) % 2 == 0:
            for dx, dy in ((0, 0), (1, 1)):
                x, y = sx + dx, sy + dy
                if 0 <= x < _GRID and 0 <= y < _GRID and c.cells[y][x] == ".":
                    c.cells[y][x] = "R"
        else:
            if 0 <= sx < _GRID and 0 <= sy < _GRID and c.cells[sy][sx] == ".":
                c.cells[sy][sx] = "R"
    single_dots = ((17, 10), (2, 11), (16, 16), (3, 4))
    for index, (x, y) in enumerate(single_dots):
        if (phase + index) % 3 != 0 and 0 <= x < _GRID and 0 <= y < _GRID and c.cells[y][x] == ".":
            c.cells[y][x] = "G"


def _draw_accessory(c: _Canvas, level: int, accessory: str = "") -> None:
    """给不同阶段叠上可换装的配饰：叶芽帽、小围巾、星星发卡。"""
    if accessory == "leaf_hat":
        # 一片偏戴在右边的小叶子，别压住头顶嫩芽。
        for x, y, ch in ((13, 5, "g"), (14, 5, "g"), (14, 4, "l"), (15, 4, "g"), (13, 4, "l")):
            if c.inside(x, y):
                c.put(x, y, ch, False)
    elif accessory == "scarf" and level >= 2:
        # 围在脖子上的暖红围巾，右边垂下一小截。
        for x in range(5, 15):
            if c.cells[11][x] not in (".", "o"):
                c.put(x, 11, "C", False)
        c.put(7, 11, "T", False)
        c.put(11, 11, "T", False)
        for y in (12, 13):
            c.put(13, y, "C", False)
            c.put(14, y + 1 if y == 12 else y, "C", False)
        c.put(14, 13, "T", False)
    elif accessory == "star_pin" and level >= 2:
        for x, y, ch in ((14, 6, "y"), (15, 6, "R"), (14, 7, "R"), (15, 7, "y"), (13, 6, "R")):
            if c.inside(x, y):
                c.put(x, y, ch, False)


def _build_canvas(
    level: int,
    blink: bool,
    *,
    sway: int = 0,
    arm: int = 0,
    wave: int = 0,
    bounce: int = 0,
    page: int = 0,
    glint: int = 0,
    flutter: int = 0,
    halo_phase: int = 0,
    mood: str = "normal",
    look: int = 0,
    wink_side: int = 1,
    accessory: str = "",
) -> _Canvas:
    """构造一帧 20×20 精灵；所有动作参数都可省略，省略时就是安静姿态。"""
    c = _Canvas()
    if level <= 1:
        _add_sprout(c, 1, sway)
        c.ellipse(10.0, 10.6, 5.6, 4.9, "b")
        c.trace_outline()
        _shade_body(c)
        _draw_belly(c, 1)
        _draw_face(c, 1, blink, mood, look, wink_side)
        _draw_accessory(c, 1, accessory)
        return c

    if level == 3:
        _add_backpack(c, bounce)
    if level >= 5:
        _add_cape_back(c, level, flutter)
    _add_sprout(c, level, sway)
    _add_body(c)
    if level == 2:
        _add_arms_open(c, arm)
    elif level == 3:
        _add_arm_raised(c, wave)
    _add_feet(c)
    c.trace_outline()
    _shade_body(c)
    _leaf_highlights(c, level, sway)
    _draw_belly(c, level)
    _draw_face(c, level, blink, mood, look, wink_side)
    if level == 3:
        _draw_backpack_details(c, bounce)
    elif level == 4:
        _draw_glasses(c, glint)
        _draw_book(c, page)
    if level >= 5:
        _draw_cape(c, level, flutter)
        _draw_button(c)
    if level >= 6:
        _draw_halo(c, halo_phase)
    _draw_accessory(c, level, accessory)
    return c


def _render_canvas(p: QPainter, ox: float, oy: float, u: float, c: _Canvas) -> None:
    """把网格画成连续色块：放大时每一格都要填满，不能留下棋盘格白缝。

    精灵面板的立绘带抗锯齿背景，而像素本体必须关闭平滑；这里独立保存
    绘制状态，调用方即使开了 Antialiasing 也不会把放大后的像素块磨碎。
    """
    pixel_size = max(0.5, u)
    p.save()
    p.setRenderHint(QPainter.Antialiasing, False)
    p.setRenderHint(QPainter.SmoothPixmapTransform, False)
    try:
        for y in range(_GRID):
            y0 = oy + y * u
            for x in range(_GRID):
                ch = c.cells[y][x]
                if ch == ".":
                    continue
                p.fillRect(QRectF(ox + x * u, y0, pixel_size, pixel_size), _PALETTE[ch])
    finally:
        p.restore()


def _draw_blob(
    p: QPainter,
    ox: float,
    oy: float,
    u: float,
    level: int,
    blink: bool,
    now: float = 0.0,
    *,
    sway: int = 0,
    arm: int = 0,
    wave: int = 0,
    bounce: int = 0,
    page: int = 0,
    glint: int = 0,
    flutter: int = 0,
    halo_phase: int = 0,
    mood: str = "normal",
    look: int = 0,
    wink_side: int = 1,
    accessory: str = "",
) -> None:
    """按等级画 20×20 像素精灵；(ox, oy) 为网格左上角，u 为一个像素格边长。"""
    del now
    level = max(1, min(6, int(level or 1)))
    _render_canvas(
        p,
        ox,
        oy,
        u,
        _build_canvas(
            level,
            blink,
            sway=sway,
            arm=arm,
            wave=wave,
            bounce=bounce,
            page=page,
            glint=glint,
            flutter=flutter,
            halo_phase=halo_phase,
            mood=mood,
            look=look,
            wink_side=wink_side,
            accessory=accessory,
        ),
    )


# ---------------------------------------------------------------------------
# 动画：呼吸、蹦跳、张望、眨眼、叶子/披风摆动、书页与镜片反光、粒子
# ---------------------------------------------------------------------------

_MOTION = {
    1: dict(sway=0.38, sway_speed=2.1, bob=0.22, bob_speed=1.7, hop=0.30, period=4.6, hop_len=0.55, levitate=0.0),
    2: dict(sway=0.30, sway_speed=2.4, bob=0.28, bob_speed=2.1, hop=0.80, period=3.4, hop_len=0.50, levitate=0.0),
    3: dict(sway=0.32, sway_speed=2.2, bob=0.30, bob_speed=2.0, hop=1.10, period=3.0, hop_len=0.52, levitate=0.0),
    4: dict(sway=0.18, sway_speed=1.5, bob=0.18, bob_speed=1.4, hop=0.28, period=4.2, hop_len=0.50, levitate=0.0),
    5: dict(sway=0.25, sway_speed=2.0, bob=0.35, bob_speed=1.9, hop=0.70, period=3.6, hop_len=0.55, levitate=0.0),
    6: dict(sway=0.20, sway_speed=1.4, bob=0.38, bob_speed=1.3, hop=0.0, period=5.0, hop_len=0.50, levitate=0.38),
}
_PARTICLE_COLORS = {
    1: ("#F7E9BF", "#E8D2A8"),
    2: ("#B4C279", "#E8D2A8"),
    3: ("#B4C279", "#E3B85C"),
    4: ("#F3E5C3", "#D5C39C"),
    5: ("#B4C279", "#F2CD78"),
    6: ("#F7E9BF", "#F2CD78", "#D6A23E"),
}


def _pulse_since(now: float, started: float, duration: float) -> float:
    """0→1→0 的柔和脉冲；started<0 表示从未触发。"""
    if started is None or started < 0:
        return 0.0
    t = now - started
    if t < 0 or t >= duration:
        return 0.0
    return math.sin(math.pi * t / duration)


def _decay_since(now: float, started: float, duration: float) -> float:
    if started is None or started < 0:
        return 0.0
    t = now - started
    if t < 0 or t >= duration:
        return 0.0
    return max(0.0, 1.0 - t / duration)


def _sprite_blink(now: float) -> bool:
    p = now % 5.2
    if 4.78 <= p <= 4.94:
        return True
    return 4.40 <= p <= 4.53 and int(now / 5.2) % 3 == 0


def _sprite_mood(now: float, poke: float, celebrate: float, hover: float, level: int) -> tuple[str, int]:
    if poke > 0.08 or celebrate > 0.08 or hover > 0.55:
        return "happy", 1
    p = now % 8.6
    if 7.55 <= p <= 7.95 and level != 4:
        return "wink", -1 if int(now / 8.6) % 2 else 1
    return "normal", 1


def _sprite_motion(
    level: int, now: float, poke: float, celebrate: float, hover: float
) -> tuple[float, float]:
    """返回 (横向摆动, 纵向位移) 两个值，单位都是像素格。"""
    prof = _MOTION[level]
    bob = math.sin(now * prof["bob_speed"] + level * 0.6) * prof["bob"]
    hop = 0.0
    if prof["hop"]:
        hp = (now + level * 0.37) % prof["period"]
        if hp < prof["hop_len"]:
            hop = math.sin(math.pi * hp / prof["hop_len"]) * prof["hop"]
    cheer = celebrate * (0.55 + 0.45 * abs(math.sin(now * 8.5)))
    lift = bob + hop + prof["levitate"] + cheer + poke * 1.9 + hover * 0.28
    sway = math.sin(now * prof["sway_speed"] + level * 0.7) * prof["sway"]
    sway += celebrate * math.sin(now * 10.0) * 0.22
    return sway, -lift


def _page_turn(now: float) -> int:
    cycle = now % 5.4
    if 1.20 <= cycle < 1.36:
        return 1
    if 1.36 <= cycle < 1.52:
        return 2
    if 1.52 <= cycle < 1.68:
        return 3
    return 0


def _glasses_glint(now: float) -> int:
    cycle = now % 6.2
    if 4.80 <= cycle < 4.92:
        return 1
    if 4.92 <= cycle < 5.04:
        return 2
    return 0


def _hash01(index: int, salt: int = 0) -> float:
    v = math.sin((index + 1) * 12.9898 + (salt + 1) * 78.233) * 43758.5453
    return v - math.floor(v)


def _draw_pixel_star(p: QPainter, cx: float, cy: float, size: float, color: str, alpha: int) -> None:
    col = QColor(color)
    col.setAlpha(max(0, min(255, alpha)))
    w = max(1.0, size)
    p.fillRect(QRectF(cx - w * 0.5, cy - w * 1.7, w, w * 3.4), col)
    p.fillRect(QRectF(cx - w * 1.7, cy - w * 0.5, w * 3.4, w), col)


def _draw_pixel_heart(p: QPainter, cx: float, cy: float, u: float, alpha: int) -> None:
    pattern = (
        (0, 0), (1, 0), (3, 0), (4, 0),
        (0, 1), (1, 1), (2, 1), (3, 1), (4, 1),
        (1, 2), (2, 2), (3, 2),
        (2, 3),
    )
    unit = max(1.0, u * 0.62)
    left = cx - 2.5 * unit
    top = cy - 2.0 * unit
    body = QColor("#F08D86")
    body.setAlpha(max(0, min(255, alpha)))
    light = QColor("#FFD9B8")
    light.setAlpha(max(0, min(255, alpha)))
    for x, y in pattern:
        color = light if (x, y) == (1, 1) else body
        p.fillRect(QRectF(left + x * unit, top + y * unit, unit + 0.4, unit + 0.4), color)


def _draw_ambient_particles(
    p: QPainter,
    now: float,
    level: int,
    base_ox: float,
    base_oy: float,
    grid_w: float,
    grid_h: float,
    unit: float,
) -> None:
    """围绕精灵的细小粒子：尘土、叶片、书页碎屑、金色光点。"""
    counts = {1: 3, 2: 4, 3: 4, 4: 3, 5: 5, 6: 7}
    count = counts.get(level, 3)
    colors = _PARTICLE_COLORS.get(level, ("#F7E9BF",))
    cx = base_ox + grid_w / 2.0
    cy = base_oy + grid_h * 0.52
    for index in range(count):
        r1 = _hash01(index, level)
        r2 = _hash01(index + 9, level + 3)
        phase = now * (0.55 + 0.35 * r1) * (1.0 if index % 2 == 0 else -1.0) + r2 * math.tau
        rx = grid_w * (0.38 + 0.16 * r2)
        ry = grid_h * (0.20 + 0.12 * r1)
        px = cx + math.cos(phase) * rx
        py = cy + math.sin(phase * 1.2 + index) * ry
        if level == 1:
            px = cx + math.sin(phase * 0.8 + index * 1.7) * grid_w * 0.46
            py = base_oy + grid_h * (0.68 - ((now * 0.08 + r1) % 0.42))
        elif level == 4:
            py = base_oy + grid_h * (0.72 - ((now * 0.11 + r1) % 0.5))
            px = cx + math.sin(now * 0.9 + index * 1.9 + level) * grid_w * 0.34
        twinkle = 0.5 + 0.5 * math.sin(now * (2.4 + r1) + index * 1.3)
        alpha = int(75 + 125 * twinkle)
        size = max(1.0, unit * (0.30 + 0.20 * r1))
        color = colors[index % len(colors)]
        if level >= 6 or (index % 3 == 0 and size >= 1.7):
            _draw_pixel_star(p, px, py, size * 0.85, color, alpha)
        else:
            col = QColor(color)
            col.setAlpha(alpha)
            p.fillRect(QRectF(px - size * 0.5, py - size * 0.5, size, size), col)


def _draw_celebration_particles(
    p: QPainter,
    now: float,
    poke_at: float,
    celebrate_at: float,
    base_ox: float,
    base_oy: float,
    grid_w: float,
    grid_h: float,
    unit: float,
) -> None:
    if poke_at is not None and poke_at >= 0:
        t = now - poke_at
        if 0 <= t < 1.4:
            for index in range(3):
                progress = min(1.0, (t / 1.4) * 1.15 + index * 0.08)
                hx = base_ox + grid_w * (0.30 + 0.20 * index) + math.sin(t * 5.0 + index) * unit * 0.6
                hy = base_oy + grid_h * 0.25 - progress * grid_h * 0.58
                alpha = int(225 * (1.0 - progress) * min(1.0, t / 0.12))
                _draw_pixel_heart(p, hx, hy, unit, alpha)
    if celebrate_at is not None and celebrate_at >= 0:
        t = now - celebrate_at
        if 0 <= t < 2.8:
            fade = min(1.0, (2.8 - t) / 0.8)
            for index in range(7):
                r1 = _hash01(index, 23)
                r2 = _hash01(index + 5, 31)
                progress = (t * (0.30 + 0.15 * r1) + r2) % 1.0
                px = base_ox + grid_w * (0.05 + 0.90 * _hash01(index, 41)) + math.sin(t * 3.2 + index) * unit * 0.8
                py = base_oy - grid_h * 0.10 + progress * grid_h * 0.95
                size = max(1.2, unit * 0.38)
                col = QColor(_PARTICLE_COLORS[6][index % 3])
                col.setAlpha(int(215 * fade * (1.0 - progress * 0.75)))
                p.fillRect(QRectF(px, py, size, size), col)
            for index in range(3):
                px = base_ox + grid_w * (0.18 + 0.32 * index)
                py = base_oy + grid_h * 0.32 - ((t * 0.6 + index * 0.22) % 0.5) * grid_h
                _draw_pixel_star(p, px, py, max(1.2, unit * 0.45), "#FFF1C9", int(220 * fade))


def _draw_pixel_note(p: QPainter, cx: float, cy: float, unit: float, alpha: int) -> None:
    col = QColor("#F6DFA6")
    col.setAlpha(max(0, min(255, alpha)))
    u = max(1.0, unit * 0.45)
    p.fillRect(QRectF(cx, cy - u * 3.0, u, u * 3.2), col)
    p.fillRect(QRectF(cx + u, cy - u * 3.0, u * 1.6, u * 0.7), col)
    p.fillRect(QRectF(cx - u * 1.2, cy - u * 0.4, u * 2.2, u * 1.6), col)


def _draw_pixel_z(p: QPainter, cx: float, cy: float, unit: float, alpha: int) -> None:
    col = QColor("#F3E8D2")
    col.setAlpha(max(0, min(255, alpha)))
    u = max(1.0, unit * 0.42)
    for dx in range(3):
        p.fillRect(QRectF(cx + dx * u, cy, u + 0.3, u + 0.3), col)
        p.fillRect(QRectF(cx + (2 - dx) * u, cy + u * 2.0, u + 0.3, u + 0.3), col)
    p.fillRect(QRectF(cx + u, cy + u, u + 0.3, u + 0.3), col)
    p.fillRect(QRectF(cx + u * 0.5, cy + u * 1.5, u * 1.2, u * 0.4), col)


def _draw_action_particles(
    p: QPainter,
    now: float,
    effect: str,
    age: float,
    base_ox: float,
    base_oy: float,
    grid_w: float,
    grid_h: float,
    unit: float,
    intensity: float = 1.0,
) -> None:
    """动作专属的小像素粒子：爱心、音符、星星、闪粉或睡眠的 Z。"""
    if not effect:
        return
    intensity = max(0.35, min(1.6, float(intensity or 1.0)))
    alpha_scale = min(1.0, intensity)
    age = max(0.0, float(age or 0.0))
    if effect == "hearts":
        for index in range(4):
            progress = (age * 0.72 + index * 0.19) % 1.0
            hx = base_ox + grid_w * (0.28 + 0.16 * index) + math.sin(age * 4.0 + index) * unit * 0.55
            hy = base_oy + grid_h * 0.30 - progress * grid_h * 0.62
            alpha = int(235 * alpha_scale * (1.0 - progress) * min(1.0, age / 0.10 + 0.2))
            _draw_pixel_heart(p, hx, hy, unit * 0.9, alpha)
    elif effect == "stars":
        for index in range(6):
            progress = (age * 0.42 + index * 0.16) % 1.0
            sx = base_ox + grid_w * (0.12 + 0.76 * _hash01(index, 11)) + math.sin(age * 2.4 + index) * unit * 0.7
            sy = base_oy + grid_h * 0.22 + progress * grid_h * 0.58
            alpha = int(240 * alpha_scale * (1.0 - progress * 0.8) * min(1.0, age / 0.08 + 0.2))
            _draw_pixel_star(p, sx, sy, max(1.1, unit * (0.42 + 0.14 * _hash01(index, 13))), "#FFF0BA", alpha)
    elif effect == "notes":
        for index in range(3):
            progress = (age * 0.62 + index * 0.27) % 1.0
            nx = base_ox + grid_w * (0.24 + 0.26 * index) + math.sin(age * 3.0 + index * 1.7) * unit * 0.7
            ny = base_oy + grid_h * 0.36 - progress * grid_h * 0.52
            alpha = int(235 * alpha_scale * (1.0 - progress) * min(1.0, age / 0.10 + 0.2))
            _draw_pixel_note(p, nx, ny, unit, alpha)
    elif effect == "sparkle":
        for index in range(5):
            progress = (age * 0.85 + index * 0.21) % 1.0
            sx = base_ox + grid_w * (0.18 + 0.64 * _hash01(index, 27))
            sy = base_oy + grid_h * (0.26 + 0.56 * _hash01(index, 33)) - progress * grid_h * 0.20
            alpha = int(240 * alpha_scale * (1.0 - progress) * abs(math.sin(age * 5.0 + index)))
            _draw_pixel_star(p, sx, sy, max(1.0, unit * 0.34), "#FFF4CF", alpha)
    elif effect == "zzz":
        for index in range(3):
            progress = (age * 0.48 + index * 0.28) % 1.0
            zx = base_ox + grid_w * (0.66 + 0.12 * index) + math.sin(age * 1.5 + index) * unit * 0.4
            zy = base_oy + grid_h * 0.42 - progress * grid_h * 0.34
            alpha = int(210 * alpha_scale * (1.0 - progress) * min(1.0, age / 0.15 + 0.25))
            _draw_pixel_z(p, zx, zy, unit, alpha)


def _sprite_level_pose(
    role: str, blink: bool, *, sway=0, arm=0, wave=0, bounce=0, page=0, glint=0,
    flutter=0, halo_phase=0, mood="normal", look=0, wink_side=1, accessory="",
) -> QImage:
    """一张角色的原生格像素图，只随姿势/表情变化，不随墙钟重画。"""
    image = QImage(_GRID, _GRID, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing, False)
    _render_canvas(p, 0.0, 0.0, 1.0, _build_canvas(
        int(role), blink, sway=sway, arm=arm, wave=wave, bounce=bounce, page=page,
        glint=glint, flutter=flutter, halo_phase=halo_phase, mood=mood,
        look=look, wink_side=wink_side, accessory=accessory,
    ))
    p.end()
    return image


def _draw_cached_sprite(
    painter: QPainter, level: int, blink: bool, x: float, y: float, unit: float,
    now: float, *, poke_at: float, celebrate_at: float, hover: float,
    animation: Any, grid_w: float, grid_h: float, level_pose_factory=None,
) -> None:
    from .sprite_anim import pixel_frame_key, SpriteAnimator, _sprite_motion
    obj = animation if animation is not None else SpriteAnimator()
    frame = obj.frame(level, now, napping=False, mood="calm", hover=hover)
    phase = frame.age / max(0.001, frame.duration)
    ident, *_ = pixel_frame_key(obj, frame)
    pose = (
        ident, frame.sway, frame.arm, frame.wave, frame.bounce, frame.page,
        frame.glint, frame.flutter, frame.halo_phase, bool(frame.blink), frame.mood,
        frame.look, frame.wink_side, frame.accessory,
        round(phase * 16) if frame.action in ("run", "read", "play", "halo") else 0,
    )
    sprite = (level_pose_factory or _sprite_level_pose)(level, pose[9], *pose[1:9], pose[11], pose[12], pose[10])
    poke = _pulse_since(now, poke_at, 1.4) if poke_at >= 0 else 0.0
    celebrate = _decay_since(now, celebrate_at, 2.8) if celebrate_at >= 0 else 0.0
    dx_cells, dy_cells = _sprite_motion(level, now, poke, celebrate, hover)
    unit = max(1.0, round(unit, 1))
    sized = sprite.scaled(round(_GRID * unit), round(_GRID * unit), Qt.IgnoreAspectRatio, Qt.FastTransformation)
    p = painter
    p.save()
    p.setRenderHint(QPainter.SmoothPixmapTransform, False)
    sy = int(math.floor(dy_cells + 0.5)) * unit
    p.drawImage(QRectF(x + dx_cells * unit, y + sy, _GRID * unit, _GRID * unit), sized)
    p.restore()


def draw_sprite_screen(
    p: QPainter,
    content: QRectF,
    snapshot: Dict[str, Any],
    now: float,
    *,
    poke_at: float = -1.0,
    celebrate_at: float = -1.0,
    hover: float = 0.0,
    animation: Any = None,
) -> None:
    """在小电脑屏幕里画一整屏小精灵：名字/阶段、精灵、进度与今日增量。

    poke_at / celebrate_at 是最近一次被点/涨字（或进化）的墙钟时间戳；
    精灵会在一小段时间里开心蹦跳、冒爱心和彩纸。
    animation 是 ``sprite_anim.SpriteFrame``（或同名字典）；传了它就用状态机
    决定动作参数，省略时退回内置的呼吸与时间动画。
    """
    snap = snapshot if isinstance(snapshot, dict) else {}
    stage = snap.get("stage") or {}
    level = int(stage.get("level", 1) or 1)
    level = max(1, min(6, level))
    stage_name = str(stage.get("stage_name") or "数码蛋")
    progress = float(stage.get("progress", 0.0) or 0.0)
    name = str(snap.get("name") or "黄鼹鼠")

    # 房间背景复用 agent 监视的像素地砖，保持同一只小电脑的气质。
    lod = 2 if content.width() >= 90 else (1 if content.width() >= 56 else 0)
    if not (isinstance(animation, dict) and animation.get("sprite_frame") is not None):
        art.draw_scene(p, content, now, False, lod, 18.0)

    w = content.width()
    h = content.height()
    pad = max(3.0, w * 0.055)
    fs = max(7.0, min(11.0, w * 0.105))
    small_fs = max(5.0, min(9.0, w * 0.068))

    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)

    p.setFont(art._cjk(fs))
    p.setPen(_TEXT)
    title = art.elide(name, 6, 10) + f" · {stage_name}"
    # 左上角留给了房间挂钟，名字与阶段放到右上角；左边多留一段避免长名字
    # 往左压到表盘上。
    clock_reserve = 22.0 if w >= 100 else 18.0
    title_rect = QRectF(
        content.left() + pad + clock_reserve,
        content.top() + pad * 0.5,
        max(10.0, w - pad * 2 - clock_reserve),
        fs * 1.4,
    )
    p.drawText(
        title_rect,
        Qt.AlignRight | Qt.AlignVCenter,
        art.elide(title, 16, 24),
    )

    # 20×20 网格居中放在中段；外圈保留一格的空白，主体不贴屏幕边。
    sprite_box_h = max(20.0, h * 0.58)
    unit = max(1.0, min((w - pad * 2) / 22.0, sprite_box_h / 22.0))
    if isinstance(animation, dict) and animation.get("sprite_frame") is not None:
        unit = max(1.0, unit)
    grid_w = _GRID * unit
    grid_h = _GRID * unit
    base_ox = content.center().x() - grid_w / 2.0
    base_oy = content.top() + pad + fs * 1.5 + (sprite_box_h - grid_h) / 2.0

    bar_w = max(24.0, w - pad * 2)
    bar_h = max(2.0, min(4.0, h * 0.045))
    bar_x = content.left() + pad
    bar_y = content.bottom() - pad - bar_h - small_fs * 1.85
    clip_top = content.top() + pad + fs * 1.25
    clip_rect = QRectF(content.left(), clip_top, w, max(1.0, bar_y - clip_top - 1.0))

    poke = _pulse_since(now, poke_at, 1.4)
    celebrate = _decay_since(now, celebrate_at, 2.8)
    hover = max(0.0, min(1.0, float(hover or 0.0)))
    anim = animation if isinstance(animation, dict) else (vars(animation) if animation is not None else None)
    action = ""
    age = 0.0
    effect = ""
    intensity = 1.0
    if anim:
        blink = bool(anim.get("blink", False))
        mood = str(anim.get("mood") or "normal")
        wink_side = int(anim.get("wink_side", 1) or 1)
        look = int(anim.get("look", 0) or 0)
        sway = int(anim.get("sway", 0) or 0)
        arm = int(anim.get("arm", 0) or 0)
        wave = int(anim.get("wave", 0) or 0)
        bounce = int(anim.get("bounce", 0) or 0)
        flutter = int(anim.get("flutter", 0) or 0)
        page = int(anim.get("page", 0) or 0)
        glint = int(anim.get("glint", 0) or 0)
        halo_phase = int(anim.get("halo_phase", 0) or 0)
        dx_cells = float(anim.get("dx_cells", 0.0) or 0.0)
        dy_cells = float(anim.get("dy_cells", 0.0) or 0.0)
        action = str(anim.get("action") or "")
        age = float(anim.get("age", 0.0) or 0.0)
        effect = str(anim.get("effect") or "")
        intensity = float(anim.get("intensity", 1.0) or 1.0)
        accessory = str(anim.get("accessory") or snap.get("equipped") or "")
    else:
        blink = _sprite_blink(now)
        mood, wink_side = _sprite_mood(now, poke, celebrate, hover, level)
        look = 0 if level == 4 else int(round(math.sin(now * 0.9 + level * 0.7) * 1.2))
        sway = int(round(math.sin(now * 3.2)))
        arm = int(round(math.sin(now * 4.4)))
        wave = int(round(math.sin(now * 3.8)))
        bounce = -1 if math.sin(now * 3.6 + 0.8) > 0.45 else 0
        flutter = int(round(math.sin(now * 3.1)))
        page = _page_turn(now)
        glint = _glasses_glint(now)
        halo_phase = int(now * 1.6) % 4
        dx_cells, dy_cells = _sprite_motion(level, now, poke, celebrate, hover)
        accessory = str(snap.get("equipped") or "")
    dx = dx_cells * unit
    dy = dy_cells * unit
    ox = base_ox + dx
    oy = base_oy + dy
    cx = base_ox + grid_w / 2.0
    lift = max(0.0, -dy_cells)

    if level >= 6:
        # 真正柔和的暖金光晕：半透明径向光叠在房间地砖上，不抢像素主体。
        pulse = 0.5 + 0.5 * math.sin(now * 2.0)
        radius = grid_w * (0.74 + 0.08 * pulse + 0.10 * celebrate)
        glow = QRadialGradient(cx + dx * 0.5, oy + grid_h / 2.0, radius)
        alpha = int(42 + 18 * pulse + 50 * celebrate)
        glow.setColorAt(0.0, QColor(255, 221, 132, alpha))
        glow.setColorAt(0.55, QColor(255, 204, 104, max(0, alpha - 20)))
        glow.setColorAt(1.0, QColor(255, 204, 104, 0))
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QRectF(cx + dx * 0.5 - radius, oy + grid_h / 2.0 - radius, radius * 2.0, radius * 2.0))
        p.restore()

    p.save()
    p.setClipRect(clip_rect)

    # 落地影子：跳起时影子变小变浅，落地时回到脚边。
    shadow_w = grid_w * max(0.20, 0.44 - lift * 0.055)
    shadow_h = max(1.2, unit * 0.55)
    shadow_y = base_oy + grid_h * 0.88
    shadow_col = QColor(20, 14, 9, max(18, int(78 - lift * 16)))
    p.setPen(Qt.NoPen)
    p.setBrush(shadow_col)
    p.drawEllipse(
        QRectF(cx + dx * 0.35 - shadow_w / 2.0, shadow_y - shadow_h / 2.0, shadow_w, shadow_h)
    )

    _draw_ambient_particles(p, now, level, base_ox, base_oy, grid_w, grid_h, unit)
    _sprite_pose = dict(
        sway=sway, arm=arm, wave=wave, bounce=bounce, page=page, glint=glint,
        flutter=flutter, halo_phase=halo_phase, mood=mood, look=look,
        wink_side=wink_side, accessory=accessory,
    )
    if isinstance(anim, dict) and anim.get("sprite_frame") is not None:
        sprite = anim["sprite_frame"]
        sy = int(math.floor(dy / unit + 0.5)) * unit
        p.save()
        p.setRenderHint(QPainter.SmoothPixmapTransform, False)
        p.drawImage(QRectF(ox, oy + sy, _GRID * unit, _GRID * unit), sprite)
        p.restore()
        # 通透的像素辉光叠在实心像素背后；坐标跟角色使用同一吸附位移。
        if level >= 6:
            phase = 0.35 * math.sin(now * 1.2) + 0.65 * poke - 0.45 * celebrate
            glow_halo = QRadialGradient(
                cx + phase, oy + sy + grid_h * 0.50, grid_w * 0.50
            )
            halo_alpha = max(0, min(255, int(46 + 18 * math.sin(now * 2.0) + 28 * celebrate)))
            glow_halo.setColorAt(0.0, QColor(255, 221, 132, halo_alpha))
            glow_halo.setColorAt(0.5, QColor(255, 204, 104, max(0, halo_alpha - 20)))
            glow_halo.setColorAt(1.0, QColor(255, 204, 104, 0))
            p.setPen(Qt.NoPen)
            p.setBrush(glow_halo)
            p.drawEllipse(
                QRectF(cx - grid_w * 0.32 + phase, oy + sy + grid_h * 0.34,
                       grid_w * 0.64, grid_h * 0.56),
            )
    else:
        _draw_blob(p, ox, oy, unit, level, blink, now, **_sprite_pose)
    _draw_action_particles(
        p, now, effect, age, base_ox, base_oy, grid_w, grid_h, unit, intensity
    )
    _draw_celebration_particles(
        p, now, poke_at, celebrate_at, base_ox, base_oy, grid_w, grid_h, unit
    )
    p.restore()

    today = int(snap.get("today_words", 0) or 0)
    total = int(snap.get("docs_words", 0) or 0)
    if w < 150:
        line = f"+{today} · 共{total}字"
        line_limit = (14, 22)
    else:
        line = f"今日+{today} 字 · 共{total} 字"
        line_limit = (18, 30)
    # 底部单独留一块信息条：进度与字数不再压在房间地毯上，也不和脚部抢位置。
    footer_h = max(15.0, bar_h + small_fs * 1.7 + 3.0)
    footer_top = content.bottom() - pad - footer_h
    footer_bottom = content.bottom() - max(2.5, pad * 0.35)
    footer = QRectF(bar_x, footer_top, bar_w, footer_bottom - footer_top)
    p.setPen(QPen(QColor(255, 243, 214, 28), 1.0))
    p.setBrush(QColor(24, 18, 13, 214))
    p.drawRoundedRect(footer, 3.0, 3.0)
    p.setPen(Qt.NoPen)
    track = QRectF(bar_x + 4.0, footer_top + 3.0, max(8.0, bar_w - 8.0), bar_h)
    p.setBrush(_BAR_BG)
    p.drawRoundedRect(track, bar_h / 2.0, bar_h / 2.0)
    ratio = max(0.0, min(1.0, progress))
    if ratio > 0.0:
        filled = QRectF(
            track.left(), track.top(),
            max(bar_h, track.width() * ratio), track.height(),
        )
        p.setBrush(_BAR_FILL_MAX if ratio >= 0.999 else _BAR_FILL)
        p.drawRoundedRect(filled, bar_h / 2.0, bar_h / 2.0)
    p.setFont(art._cjk(small_fs))
    p.setPen(_SUBTEXT)
    p.drawText(
        QRectF(track.left(), track.bottom() + 1.0, track.width(), small_fs * 1.4),
        Qt.AlignLeft | Qt.AlignVCenter,
        art.elide(line, *line_limit),
    )
    p.restore()


@lru_cache(maxsize=128)
def _pixel_canvas_sprite(
    level: int, blink: bool, sway: int, arm: int, wave: int, bounce: int, page: int,
    glint: int, flutter: int, halo_phase: int, mood: str, look: int, wink_side: int, accessory: str,
) -> QImage:
    """Integer-pixel sprite only; projection scale, gradients, particles stay live."""
    image = QImage(_GRID, _GRID, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing, False)
    _render_canvas(p, 0.0, 0.0, 1.0, _build_canvas(
        level, blink, sway=sway, arm=arm, wave=wave, bounce=bounce, page=page,
        glint=glint, flutter=flutter, halo_phase=halo_phase, mood=mood,
        look=look, wink_side=wink_side, accessory=accessory,
    ))
    p.end()
    return image


def pixel_canvas_grid(level: int, **pose) -> QImage:
    """20×20 authored sprite before the widget's pixel-preserving scale."""
    return _pixel_canvas_sprite(max(1, min(6, int(level))), **pose)


def pixel_canvas_image(level: int, unit: float, **pose) -> QImage:
    """Scale a cached native pixel grid, without re-rasterising each motion tick."""
    grid = _pixel_canvas_sprite(max(1, min(6, int(level))), **pose)
    size = max(1, round(_GRID * unit))
    return grid.scaled(max(_GRID, round(size)), max(_GRID, round(size)), Qt.IgnoreAspectRatio, Qt.FastTransformation)
