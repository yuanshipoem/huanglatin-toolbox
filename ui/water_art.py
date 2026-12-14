"""小电脑屏幕的像素水屏：**整块屏幕就是一缸水**，没有杯子。

视觉纪律：
- 全屏统一像素格：列宽 / 行高都由 cell 推出，所有水体、气泡、微粒、
  水面台阶都落在同一套格子上，缩放后仍然是"像素画"而不是矢量图形；
- 水面按 **1/3 格**吸附（约 2px）：多频正弦叠加出连绵弧线，台阶如像素画
  的 45° 斜线，静水细纹、晃动才起大浪；边缘 1px 深色描边；
- 水体平涂四档（水面 / 亮带 / 主体 / 深水），不做渐变，保住像素画的硬边；
  抖色与颗粒逐列贴着各自水面，倾斜时不会飘到空气区；
- 水永远是冷青蓝，不跟随姜黄 accent：黄鼹鼠米黄底、暗鼹鼠墨绿底都能跳出来。

性能纪律：
- 屏底点阵 + 屏幕框 + 四角暗角缓存成两张图（bg / overlay）；
- 每帧只按列填 3 段色块 + 若干装饰像素，20 列量级，30fps 很轻。

坐标纪律：
- 缓存图是局部坐标，落位时统一 (x0, y0) 贴回，绝不当绝对坐标用。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap

from .agent_art import PHOSPHOR, _mono
from .theme import Theme
from .water_physics import WaterPhysics

# ---------------------------------------------------------------- 缓存


@dataclass
class _Layers:
    key: tuple = ()
    bg: QPixmap | None = None
    overlay: QPixmap | None = None
    cell: float = 3.0


_LAYERS = _Layers()


def _theme_ink(dark: bool, key: str) -> tuple[str, str, str, str]:
    """返回 (屏底, 点阵, 框线, 文字)。"""
    if key == "cream":
        return "#FFF7D9", "#D9BC84", "#8A6420", "#4B3712"
    if key == "retro":
        return "#101A16", "#33422A", "#B8822C", "#E8C070"
    if dark:
        return "#07110F", "#1D3A33", "#2A6E62", PHOSPHOR
    return "#EAF4F7", "#9CC2CE", "#4E7C8C", "#20424D"


def _water_colors(dark: bool, key: str) -> tuple[str, str, str, str]:
    """返回 (深水, 主体, 亮部, 水面高光)。统一冷青蓝。"""
    if key == "cream":
        return "#04405A", "#0E86AE", "#31BCDF", "#AEEBFF"
    if key == "retro":
        return "#064E66", "#17C4E8", "#6FE6FF", "#C9F6FF"
    if dark:
        return "#084F68", "#22C2E8", "#7FE8FF", "#CFF8FF"
    return "#08506F", "#1287AE", "#3FB0D4", "#AEE4F8"


def _px(painter: QPainter, x: float, y: float, w: float, h: float,
        color: str | QColor, alpha: int = 255) -> None:
    if w <= 0 or h <= 0:
        return
    c = QColor(color)
    c.setAlpha(max(0, min(255, alpha)))
    painter.setPen(Qt.NoPen)
    painter.setBrush(c)
    painter.drawRect(QRectF(round(x), round(y), round(w), round(h)))


def _label(painter: QPainter, rect: QRectF, align, text: str,
           color: str, shadow: QColor) -> None:
    """像素字：先落 1px 影子再压主色，水里水外都能读。"""
    painter.setPen(shadow)
    painter.drawText(rect.translated(1, 1), align, text)
    painter.setPen(QColor(color))
    painter.drawText(rect, align, text)


def _build_layers(cw: float, ch: float, dark: bool, key: str,
                  cell: float, u: float) -> None:
    ckey = (round(cw, 1), round(ch, 1), dark, key, round(cell, 2))
    if ckey == _LAYERS.key:
        return
    _LAYERS.key = ckey
    _LAYERS.cell = cell
    base, grid_c, frame_c, _ink = _theme_ink(dark, key)

    # ---- 底层：屏底色 + 格点 ----
    bg = QPixmap(int(cw), int(ch))
    bg.fill(Qt.transparent)
    qb = QPainter(bg)
    qb.setRenderHint(QPainter.Antialiasing, False)
    qb.fillRect(QRectF(0, 0, cw, ch), QColor(base))
    dot = QColor(grid_c)
    dot.setAlpha(26 if dark else 32)
    qb.setPen(Qt.NoPen)
    qb.setBrush(dot)
    step = max(3.0, cell)
    gy = step / 2.0
    while gy < ch:
        gx = step / 2.0
        while gx < cw:
            qb.drawRect(QRectF(round(gx), round(gy), 1, 1))
            gx += step
        gy += step
    qb.end()
    _LAYERS.bg = bg

    # ---- 叠加层：屏幕内框 + 四角块状暗角，压在水上 ----
    ov = QPixmap(int(cw), int(ch))
    ov.fill(Qt.transparent)
    qo = QPainter(ov)
    qo.setRenderHint(QPainter.Antialiasing, False)
    qo.setPen(Qt.NoPen)
    fr = QColor(frame_c)
    fr.setAlpha(150 if dark else 125)
    qo.setBrush(fr)
    t = max(1.0, round(u * 0.55))
    qo.drawRect(QRectF(0, 0, cw, t))
    qo.drawRect(QRectF(0, ch - t, cw, t))
    qo.drawRect(QRectF(0, 0, t, ch))
    qo.drawRect(QRectF(cw - t, 0, t, ch))

    sh = QColor("#000000")
    sh.setAlpha(42 if dark else 26)
    qo.setBrush(sh)
    k = max(2.0, round(cell))
    qo.drawRect(QRectF(0, 0, k, k))
    qo.drawRect(QRectF(cw - k, 0, k, k))
    qo.drawRect(QRectF(0, ch - k, k, k))
    qo.drawRect(QRectF(cw - k, ch - k, k, k))
    qo.end()
    _LAYERS.overlay = ov


# ---------------------------------------------------------------- 主绘制


def draw_water_screen(
    painter: QPainter,
    content: QRectF,
    physics: WaterPhysics,
    ratio: float,
    count: int,
    goal_ml: int = 2000,
    amount_ml: int = 250,
    seconds_until_due: float | None = None,
    now: float = 0.0,
    burst: float = 0.0,
) -> None:
    """整屏像素水缸。burst 0..1 为记录成功时水面扫过的亮线。"""
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, False)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, False)

    dark = Theme.dark
    key = Theme.mode()
    x0, y0 = content.left(), content.top()
    cw, ch = content.width(), content.height()
    if cw < 20 or ch < 16:
        painter.restore()
        return

    u = max(1.0, min(cw / 64.0, ch / 46.0))
    # 裁到屏幕内容区：水团、水花飞到边界时不许溢出到外壳上
    painter.setClipRect(content)
    # 像素块：屏幕越宽块越大，保证"一眼看出是格子"而不是细密噪点
    cell = max(2.0, round(min(cw / 20.0, ch / 14.0)))
    cols = max(4, int(round(cw / cell)))
    rows = max(4, int(round(ch / cell)))
    cell_x = cw / cols
    cell_y = ch / rows

    _build_layers(cw, ch, dark, key, cell, u)
    if _LAYERS.bg is not None:
        painter.drawPixmap(int(x0), int(y0), _LAYERS.bg)

    _base, _grid_c, frame_c, ink_c = _theme_ink(dark, key)
    deep, main_c, light_c, top_c = _water_colors(dark, key)

    ratio = max(0.0, min(1.0, float(ratio)))
    t = physics.t
    slosh = max(-1.6, min(1.6, physics.slosh * 0.05))
    lean = max(-1.0, min(1.0, physics.tilt / WaterPhysics.TILT_LIMIT))

    bottom = y0 + ch
    mid_x = x0 + cw / 2.0
    # 视觉水位轻微抬升：小屏幕上行数少，线性映射会让低水位显得几乎没水
    visual = ratio ** 0.85
    # 顶部恒留一格空气：水面线不穿过 HUD 文字，也像真的水箱不会 100% 满
    air = cell_y
    surface_y = y0 + air + (ch - air) * (1.0 - visual)
    base_row = (surface_y - y0) / cell_y
    # 水浅时收窄波动，不然整列被削掉会闪；水面逼近顶部时也要收，
    # 否则满水会在 HUD 下方凹出一块突兀的空白
    amp_scale = max(0.0, min(1.0, (rows - base_row) / 2.5))
    headroom = max(0.0, base_row - 1.2)
    amp_scale = min(amp_scale, max(0.0, min(1.0, headroom / 0.9)))
    # 静水只留细纹，晃动才起大浪：一直大幅涌动会显得像永动装置
    wave_gain = 0.40 + 0.60 * min(1.0, abs(slosh) * 2.0 + abs(lean) * 0.55)

    # ---- 水面：横向半格采样 + 纵向半格量化 ----
    # 原来按整格吸附，相邻十几列会锁进同一行，一串同高度的长平台读起来
    # 就是一排直线。这里把水面网格细分一半：台阶细一倍、上下错开半格，
    # 弧线才浮得出来，而每级台阶仍是硬边方块（不做抗锯齿，保住像素感）。
    # 每格横向切 3 份（约 2px），纵向也按 1/3 格量化：
    # 台阶高度≈2px，宽度通常 2~3px，正好是像素画里 45° 斜线的比例。
    SUB = 3
    s_cols = cols * SUB
    s_hw = cw / s_cols
    surf: List[float] = []
    for i in range(s_cols):
        xr = (i + 0.5) / s_cols          # 0..1 全屏归一化横坐标
        # 三频叠加：1.3 个起伏的主弧 + 两段次浪 + 边缘碎浪。
        # 主频不能太低，否则整屏只有一个大 V，看着像被压凹的板子。
        v = math.sin(xr * 8.2 - t * 0.92) * 0.86
        v += math.sin(xr * 15.4 + t * 1.48) * 0.40
        v += math.sin(xr * 26.0 - t * 2.20) * 0.17
        v = v * amp_scale * wave_gain + slosh * amp_scale * 1.25
        v += lean * (xr * 2.0 - 1.0) * 3.2 * amp_scale
        # 1/3 格量化：相邻亚列常只差一份，堆出来是连续弧而不是方台
        surf.append(max(0.5, min(rows, round((base_row + v) * SUB) / float(SUB))))

    # 只削真正的孤立尖刺（左右都差 1.5 格以上）。中值滤波会把 1 列宽的
    # 台阶整段抹平，那正是"直线感"的来源，所以不再做全段滤波。
    for i in range(1, s_cols - 1):
        if (abs(surf[i] - surf[i - 1]) >= 1.5
                and abs(surf[i] - surf[i + 1]) >= 1.5):
            surf[i] = round((surf[i - 1] + surf[i + 1]) * SUB / 2.0) / float(SUB)

    # 整格列水位：气泡 / 微粒 / 刻度 / 水花都按所在列的真实水面判断
    col_rows = [int(round(min(surf[c * SUB:(c + 1) * SUB]))) for c in range(cols)]
    min_surf = min(surf)
    deep_row = max(0, rows - 2)

    # ---- 水团起跳 / 回落时，那一带水面鼓起：水是被"带"出去的，不是凭空飞的 ----
    drop_col = int((mid_x + physics.droplet_side * cw * 0.26 - x0) / cell_x)
    if physics.droplet_active:
        drop_i = int((mid_x + physics.droplet_side * cw * 0.26 - x0) / s_hw)
        for i in range(max(0, drop_i - 4), min(s_cols, drop_i + 5)):
            surf[i] = max(0.5, surf[i] - (4 - abs(i - drop_i)) / float(SUB))
        col_rows = [int(round(min(surf[c * SUB:(c + 1) * SUB]))) for c in range(cols)]
        min_surf = min(surf)

    has_water = ratio > 0.002

    # ---- 水体：同高度的连续段合并成块 ----
    # 平台区仍是一整格宽的硬边大色块，只有拐角处冒出半格砖，
    # 于是"大像素块 + 平滑轮廓"同时成立，水体不会退化成竖条纹。
    if has_water:
        edge = max(1.0, round(u * 0.55))
        i = 0
        while i < s_cols:
            j = i
            while j + 1 < s_cols and surf[j + 1] == surf[i]:
                j += 1
            top = y0 + surf[i] * cell_y
            if top < bottom:
                x = x0 + round(i * s_hw)
                w = x0 + round((j + 1) * s_hw) - x
                y1 = top + cell_y * 0.62
                y2 = top + cell_y * 1.62
                _px(painter, x, y2, w, bottom - y2, main_c)
                _px(painter, x, y1, w, y2 - y1, light_c)
                # 水唇：1px 深线压出硬轮廓，下面叠一条高光
                _px(painter, x, top, w, edge, deep, 245)
                _px(painter, x, top + edge, w, max(1.0, y1 - top - edge),
                    top_c, 238)
            i = j + 1

        # 深水带：底部两行压暗，水体有纵深
        if min_surf < deep_row:
            deep_y = y0 + round(deep_row * cell_y)
            _px(painter, x0, deep_y, cw, bottom - deep_y, deep)

        # ---- 半格棋盘抖色：贴着各列自己的水面做过渡 ----
        # 用全局最高水位会让倾斜时低水位一侧的抖色飘到空气里，必须逐列判断
        half_w = max(1.0, round(cell_x / 2.0))
        half_h = max(1.0, round(cell_y / 2.0))
        for c in range(cols):
            start = col_rows[c] + 1
            r = start
            row_i = 0
            while r < min(deep_row, start + 3):
                row_y = y0 + r * cell_y
                if (c + row_i) % 2 == 0:
                    _px(painter, x0 + round(c * cell_x) + half_w, row_y,
                        half_w, half_h, light_c, 34)
                r += 0.5
                row_i += 1

        # ---- 水下折射纹：两道光柱缓慢横移，很淡，但水体立刻"活"起来 ----
        for k in range(2):
            gx = x0 + cw * ((0.26 + 0.44 * k) + 0.035 * math.sin(t * 0.85 + k * 2.1))
            gw = max(2.0, round(cell_x))
            gc = max(0, min(cols - 1, int((gx - x0) / cell_x)))
            g_top = y0 + col_rows[gc] * cell_y + cell_y * 0.6
            if g_top < bottom:
                _px(painter, gx, g_top, gw, bottom - g_top, light_c, 26)

        # ---- 水体颗粒：逐列从自己的水面往下铺，绝不越出水面到空气区 ----
        for c in range(cols):
            x = x0 + round(c * cell_x)
            w = x0 + round((c + 1) * cell_x) - x
            r = col_rows[c] + 2
            while r < deep_row:
                row_y = y0 + round(r * cell_y)
                row_h = y0 + round((r + 1) * cell_y) - row_y
                # 哈希取点：避免规则式把颗粒连成斜线
                if (c * 13 + r * 29 + c * r * 7) % 11 == 0:
                    _px(painter, x, row_y, w, row_h,
                        deep if (c + r) % 2 else light_c, 16 if dark else 26)
                r += 1

        # ---- 水下微粒：细碎的像素浮尘，压住"整块平涂太干净" ----
        for i in range(16):
            fx = x0 + ((i * 0.371 + 0.07) % 1.0) * cw
            fy = y0 + ((i * 0.613 + t * 0.010) % 1.0) * ch
            fc = max(0, min(cols - 1, int((fx - x0) / cell_x)))
            # 用该列真实水面判断：倾斜时平均水位会高估，微粒就飘到空气里了
            if fy < y0 + col_rows[fc] * cell_y + cell_y * 0.5:
                continue
            _px(painter, fx, fy, max(1.0, u * 0.5), max(1.0, u * 0.5),
                light_c, 58)

        # ---- 气泡：从底部升到水面 ----
        for i in range(7):
            seed = i / 7.0
            life = (t * (0.17 + seed * 0.09) + seed * 2.3) % 1.0
            bx = x0 + cw * (0.10 + 0.80 * ((i * 0.618) % 1.0))
            bx += math.sin(t * 1.4 + i * 1.7) * u * 1.4
            bc = max(0, min(cols - 1, int((bx - x0) / cell_x)))
            local_surface = y0 + col_rows[bc] * cell_y
            by = bottom - life * (bottom - local_surface)
            if by < local_surface + cell_y * 1.2:
                continue
            sz = max(1.0, round((0.9 + (i % 3) * 0.35) * u))
            _px(painter, bx, by, sz, sz, top_c, 135)

        # ---- 水面波光：按列闪，跟着 t 走，读起来是流动的 ----
        flick = int(t * 5)
        for c in range(cols):
            if (c * 3 + flick) % 8 != 0:
                continue
            r = col_rows[c]
            if r >= rows:
                continue
            x = x0 + round(c * cell_x)
            w = x0 + round((c + 1) * cell_x) - x
            ya = y0 + round(r * cell_y)
            _px(painter, x, ya + cell_y * 0.46, round(w * 0.62), max(1.0, round(u * 0.45)),
                "#FFFFFF", 72)

        # ---- 倾斜：高侧水面飞散的水花 ----
        if abs(lean) > 0.30:
            # lean > 0 时水面右低左高（shift 让右侧行号更大），水花要甩在高的那一侧
            side = -1.0 if lean > 0 else 1.0
            edge_col = cols - 1 if side > 0 else 0
            edge_y = y0 + col_rows[edge_col] * cell_y
            ex = mid_x + side * cw * 0.36
            for k in range(4):
                ph2 = (t * 2.4 + k * 0.72) % 1.0
                fy = edge_y - math.sin(ph2 * math.pi) * ch * 0.16
                fx = ex + side * k * cell * 0.85
                _px(painter, fx, fy, max(1.0, u * 0.85), max(1.0, u * 0.85),
                    top_c, int(205 * (1 - ph2)))

        # ---- 甩顶水团：上升 → 贴顶 → 滑落 ----
        if physics.droplet_active:
            p = physics.droplet_p
            side = physics.droplet_side
            # 起点贴住隆起的水柱顶，飞起来才像"从水里甩出去的"
            sx = x0 + (drop_col + 0.5) * cell_x
            sy = y0 + col_rows[min(cols - 1, max(0, drop_col))] * cell_y + cell_y * 0.4
            ex = mid_x + side * cw * 0.30
            ey = y0 + cell_y * 1.6
            dx = sx + (ex - sx) * p
            dy = sy + (ey - sy) * p - math.sin(p * math.pi) * ch * 0.10
            sz = max(2.0, round(2.4 * u))
            if physics.droplet_phase == "rise":
                for k in range(1, 4):
                    _px(painter, dx + side * k * cell * 0.55, dy + k * cell * 0.85,
                        sz * 0.5, sz * 0.5, light_c, 150 - k * 25)
            elif physics.droplet_phase == "stick":
                for k in (-2, -1, 1, 2):
                    _px(painter, dx + k * cell * 0.8,
                        dy + abs(k) * cell * 0.35 + math.sin(t * 9 + k) * cell * 0.2,
                        max(1.0, u), max(1.0, u), top_c, 190)
            _px(painter, dx - sz / 2, dy - sz / 2, sz, sz, top_c, 250)

        # ---- 记录成功：水面上扫过一道亮线 ----
        if burst > 0.01:
            a = int(200 * (1.0 - burst))
            yy = surface_y + cell_y * (0.5 - burst * 3.0)
            _px(painter, x0, yy, cw, max(1.0, u * 0.9), top_c, a)
            _px(painter, x0, yy + cell_y * 1.1, cw * (0.3 + 0.5 * burst),
                max(1.0, u * 0.55), light_c, a // 2)

    # ---- 空缸：底部一条像素虚线，别看起来像坏屏 ----
    if ratio <= 0.002:
        dash = cell * 0.9
        dx = x0 + dash
        while dx < x0 + cw - dash:
            _px(painter, dx, bottom - max(2.0, u * 1.2), dash * 0.6,
                max(1.0, u * 0.9), light_c, 90)
            dx += dash * 2.4

    # ---- 左侧刻度尺：与水面对齐，最高一格只到 80% 水位，避开顶部 HUD ----
    tick_x = x0 + max(2.0, round(u * 1.4))
    tick_w = max(2.0, round(2.6 * u))
    tick_h = max(2.0, round(u * 1.1))
    dim = QColor(frame_c)
    dim.setAlpha(125 if dark else 135)
    for i in range(5):
        v = 0.24 + i * 0.14
        ty = y0 + round(air + (ch - air) * (1.0 - v))
        if ratio >= v - 0.001:
            # 刻度跨空气和水两种底色，统一先落 1px 黑影，任何水位都看得见
            _px(painter, tick_x, ty, tick_w, tick_h, "#000000", 95)
            _px(painter, tick_x, ty, max(1.0, tick_w - 1),
                max(1.0, tick_h - 1), top_c, 235)
        else:
            _px(painter, tick_x, ty, tick_w * 0.7, tick_h, dim, 255)

    # ---- HUD ----
    shadow = QColor("#000000")
    shadow.setAlpha(120 if dark else 80)
    f_big = _mono(max(7, int(7 * u)))
    f_small = _mono(max(6, int(6.4 * u)))

    painter.setFont(f_big)
    _label(painter, QRectF(x0 + 2.5 * u, y0 + 0.6 * u, 20 * u, 7.5 * u),
           Qt.AlignLeft | Qt.AlignVCenter, "H2O", ink_c, shadow)
    _label(painter, QRectF(x0 + cw - 38 * u, y0 + 0.6 * u, 35.5 * u, 7.5 * u),
           Qt.AlignRight | Qt.AlignVCenter, f"{count:02d}CUP", ink_c, shadow)

    # 底部：百分比 + 倒计时（水位本身就是进度条，不再画条）
    pct = int(round(ratio * 100))
    painter.setFont(f_big)
    _label(painter, QRectF(x0 + 2.5 * u, y0 + ch - 10 * u, 24 * u, 7 * u),
           Qt.AlignLeft | Qt.AlignVCenter, f"{pct}%", top_c, shadow)

    due_now = seconds_until_due is None or seconds_until_due <= 0
    if due_now:
        next_txt = "READY"
    else:
        mm = int(seconds_until_due // 60)
        ss = int(seconds_until_due % 60)
        next_txt = f"{mm:02d}:{ss:02d}"
    painter.setFont(f_small)
    _label(painter, QRectF(x0 + cw - 38 * u, y0 + ch - 10 * u, 35.5 * u, 7 * u),
           Qt.AlignRight | Qt.AlignVCenter, next_txt,
           top_c if due_now else light_c, shadow)

    # ---- 屏幕叠加：内框 + 四角暗角 ----
    if _LAYERS.overlay is not None:
        painter.drawPixmap(int(x0), int(y0), _LAYERS.overlay)

    # ---- CRT 扫描线：极淡，别把像素画糊 ----
    scan_y = y0 + ((t * 5.5 * u) % ch)
    scan = QColor("#000000" if dark else "#2A6E7A")
    scan.setAlpha(10 if dark else 6)
    painter.fillRect(QRectF(x0, scan_y, cw, max(1.0, u * 0.7)), scan)

    painter.restore()
