"""像素天气图标与屏幕天气角标：和 agent_art 同一套像素画法。

图标纪律（沿用 v3 设计的像素纪律）：
- 16×16 网格、整数单元，禁半像素；
- 平涂 + 1px 描边，不用模糊和渐变；
- 颜色走 Theme.palette()，深浅主题自适应——深色下太阳/月亮更亮、雨滴云朵更柔和。

图标 key（与 core/weather.py 的 weather_icon 输出一一对应）：
sun / moon / partly / moon-partly / cloud / drizzle / rain / snow / fog / storm
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen

from .agent_art import AMBER, PHOSPHOR, _alpha, _cjk, _mono, snap
from .theme import Theme

# 图标画布是 16×16 的逻辑网格，调用方按需缩放
GRID = 16


def _p(painter: QPainter, x: float, y: float, w: float = 1.0, h: float = 1.0) -> None:
    """画一个网格单元（x/y 是网格坐标，w/h 是跨几个单元）。"""
    painter.drawRect(QRectF(x, y, w, h))


def _color(hex_color: str) -> QColor:
    return QColor(hex_color)


def draw_weather_icon(
    painter: QPainter,
    key: str,
    rect: QRectF,
    color: str | None = None,
    sub_color: str | None = None,
    ink_color: str | None = None,
) -> None:
    """在 rect 内画一个像素天气图标。

    `color` 传 None 时按当前主题自适应配色；传了就用指定色（适合强调位）。
    屏幕内（深色显像管）场景可传 `color`+`sub_color`+`ink_color` 一组磷光色，
    让云/雨滴/雪分层，同时不随外壳主题变暗。
    rect 不必是正方形，图标按 16×16 网格等比缩放到 rect 内居中。
    """
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, False)

    # 缩放到 rect 内居中，取较小边，保证图标不拉伸变形
    scale = min(rect.width(), rect.height()) / GRID
    ox = rect.left() + (rect.width() - GRID * scale) / 2
    oy = rect.top() + (rect.height() - GRID * scale) / 2
    painter.translate(ox, oy)
    painter.scale(scale, scale)

    p = Theme.palette()
    if color is None:
        # 天气图标用主题强调色为主色，深色主题下自动更亮
        main = p.accent
        sub = p.text_secondary
        ink = p.text
    else:
        main = color
        sub = sub_color if sub_color is not None else color
        ink = ink_color if ink_color is not None else color

    painter.setPen(Qt.NoPen)
    painter.setBrush(_color(main))

    if key == "sun":
        # 太阳：中心实心 + 8 条光芒，全部整数像素（半像素在小尺寸下会丢像素）
        painter.setBrush(_color(main))
        painter.drawRect(QRectF(5, 5, 6, 6))   # 中心 3×3
        painter.drawRect(QRectF(7, 1, 2, 2))   # 上
        painter.drawRect(QRectF(7, 13, 2, 2))  # 下
        painter.drawRect(QRectF(1, 7, 2, 2))   # 左
        painter.drawRect(QRectF(13, 7, 2, 2))  # 右
        painter.drawRect(QRectF(3, 3, 2, 2))   # 左上
        painter.drawRect(QRectF(11, 3, 2, 2))  # 右上
        painter.drawRect(QRectF(3, 11, 2, 2))  # 左下
        painter.drawRect(QRectF(11, 11, 2, 2)) # 右下

    elif key == "moon":
        # 弯月：用整数像素矩形拼出月牙，不用 Clear 挖洞（挖洞在小尺寸下
        # 会露出深色玻璃，看起来像"镂空的洞"）。月牙右侧厚、左侧尖。
        painter.setBrush(_color(main))
        painter.drawRect(QRectF(8, 3, 4, 2))   # 上沿右侧厚
        painter.drawRect(QRectF(7, 5, 5, 2))
        painter.drawRect(QRectF(7, 7, 5, 2))
        painter.drawRect(QRectF(8, 9, 4, 2))   # 下沿右侧厚
        painter.drawRect(QRectF(9, 11, 3, 1))  # 底部尖

    elif key == "partly":
        # 多云：太阳在后 + 云在前。太阳用整数像素，别用半像素（小尺寸下会丢像素）
        painter.setBrush(_color(main))
        painter.drawRect(QRectF(6, 2, 4, 4))   # 太阳中心
        painter.drawRect(QRectF(7, 0, 2, 2))   # 上光芒
        painter.drawRect(QRectF(7, 6, 2, 2))   # 下光芒
        painter.drawRect(QRectF(4, 3, 2, 2))   # 左光芒
        painter.drawRect(QRectF(10, 3, 2, 2))  # 右光芒
        # 云
        painter.setBrush(_color(sub))
        painter.drawRect(QRectF(4, 8, 8, 3))
        painter.drawRect(QRectF(5, 7, 6, 2))
        painter.drawRect(QRectF(7, 6, 3, 2))

    elif key == "moon-partly":
        # 夜间多云：实心月牙 + 云。月牙同样用像素拼、不挖洞。
        painter.setBrush(_color(main))
        painter.drawRect(QRectF(8, 2, 3, 2))
        painter.drawRect(QRectF(7, 4, 4, 2))
        painter.drawRect(QRectF(7, 6, 4, 2))
        painter.setBrush(_color(sub))
        painter.drawRect(QRectF(4, 8, 8, 3))
        painter.drawRect(QRectF(5, 7, 6, 2))
        painter.drawRect(QRectF(7, 6, 3, 2))

    elif key == "cloud":
        painter.setBrush(_color(sub))
        painter.drawRect(QRectF(3, 10, 10, 3))
        painter.drawRect(QRectF(5, 8, 7, 2))
        painter.drawRect(QRectF(7, 7, 3, 2))

    elif key == "drizzle":
        painter.setBrush(_color(sub))
        painter.drawRect(QRectF(3, 7, 10, 3))
        painter.drawRect(QRectF(5, 5, 7, 2))
        painter.drawRect(QRectF(7, 4, 3, 2))
        painter.setBrush(_color(main))
        painter.drawRect(QRectF(6, 12, 1, 2))
        painter.drawRect(QRectF(9, 12, 1, 2))

    elif key == "rain":
        painter.setBrush(_color(sub))
        painter.drawRect(QRectF(3, 6, 10, 3))
        painter.drawRect(QRectF(5, 4, 7, 2))
        painter.drawRect(QRectF(7, 3, 3, 2))
        painter.setBrush(_color(main))
        painter.drawRect(QRectF(5, 11, 1, 3))
        painter.drawRect(QRectF(8, 11, 1, 3))
        painter.drawRect(QRectF(11, 11, 1, 3))

    elif key == "snow":
        painter.setBrush(_color(sub))
        painter.drawRect(QRectF(3, 6, 10, 3))
        painter.drawRect(QRectF(5, 4, 7, 2))
        painter.drawRect(QRectF(7, 3, 3, 2))
        painter.setBrush(_color(ink))
        painter.drawRect(QRectF(5, 11, 1, 1))
        painter.drawRect(QRectF(8, 11, 1, 1))
        painter.drawRect(QRectF(11, 11, 1, 1))
        painter.drawRect(QRectF(6.5, 13, 1, 1))
        painter.drawRect(QRectF(9.5, 13, 1, 1))

    elif key == "fog":
        painter.setBrush(_color(sub))
        painter.drawRect(QRectF(2, 5, 12, 2))
        painter.drawRect(QRectF(3, 9, 10, 2))
        painter.drawRect(QRectF(4, 13, 8, 2))

    elif key == "storm":
        painter.setBrush(_color(sub))
        painter.drawRect(QRectF(3, 6, 10, 3))
        painter.drawRect(QRectF(5, 4, 7, 2))
        painter.drawRect(QRectF(7, 3, 3, 2))
        painter.setBrush(_color(main))
        painter.drawRect(QRectF(8, 11, 2, 1))
        painter.drawRect(QRectF(9, 10, 1, 1))
        painter.drawRect(QRectF(9, 12, 1, 1))
        painter.drawRect(QRectF(8.5, 13, 1, 1))

    else:  # 兜底画一个问号圆点
        painter.setBrush(_color(sub))
        painter.drawEllipse(QRectF(4, 4, 8, 8))

    painter.restore()


def _wind_level(speed: float) -> str:
    """风速 km/h → 风力等级描述。"""
    if speed < 5:
        return "无风"
    if speed < 12:
        return "微风"
    if speed < 20:
        return "和风"
    if speed < 29:
        return "清风"
    if speed < 39:
        return "强风"
    if speed < 50:
        return "疾风"
    return "狂风"


def _humidity_desc(humidity: float) -> str:
    """湿度 → 口语化描述。"""
    if humidity < 30:
        return "干燥"
    if humidity < 60:
        return "舒适"
    if humidity < 80:
        return "微潮"
    return "潮湿"


def _feel_tip(apparent: float) -> str:
    """体感 → 一句贴心的提示语。"""
    if apparent <= -10:
        return "冻透了"
    if apparent <= 0:
        return "冷飕飕"
    if apparent <= 10:
        return "有点凉"
    if apparent <= 20:
        return "正舒服"
    if apparent <= 28:
        return "暖洋洋"
    if apparent <= 34:
        return "有点热"
    return "热坏了"


def _weather_mood(icon_key: str) -> str:
    """天气图标 → 一句俏皮的问候语。"""
    return {
        "sun": "晴空万里",
        "moon": "月色正好",
        "partly": "云间有晴",
        "moon-partly": "月隐云后",
        "cloud": "阴云密布",
        "drizzle": "细雨绵绵",
        "rain": "雨声淅沥",
        "snow": "雪花飘飘",
        "fog": "雾里看花",
        "storm": "雷声滚滚",
    }.get(icon_key, "天气多变")


def _draw_rain_animation(
    painter: QPainter,
    rect: QRectF,
    t: float,
    count: int = 8,
    color: str = "#9FC6D8",
) -> None:
    """雨滴下落动画：若干条斜线从顶部落到底部，循环。"""
    painter.setPen(Qt.NoPen)
    for i in range(count):
        speed = 14.0 + (i % 4) * 3.0
        phase = (t * speed + i * 23.0) % (rect.height() + 8.0)
        x = rect.left() + (i * 13 + 5) % max(1.0, rect.width())
        y = rect.top() + phase - 8.0
        painter.setBrush(_alpha(color, 0.5 + 0.3 * (i % 2)))
        painter.drawRect(QRectF(round(x), round(y), 1.0, 3.0))


def _draw_snow_animation(
    painter: QPainter,
    rect: QRectF,
    t: float,
    count: int = 10,
    color: str = "#F0E4C4",
) -> None:
    """雪花飘落动画：若干点缓慢下坠 + 左右摆动。"""
    import math as _m
    painter.setPen(Qt.NoPen)
    for i in range(count):
        speed = 4.0 + (i % 3) * 1.5
        y = (t * speed + i * 17.0) % (rect.height() + 6.0) - 3.0
        x = rect.left() + (rect.width() * 0.5) + _m.sin(t * 0.8 + i * 1.3) * (rect.width() * 0.4)
        painter.setBrush(_alpha(color, 0.5 + 0.35 * (i % 3) / 2.0))
        painter.drawRect(QRectF(round(x), round(y), 2.0, 2.0))


def _draw_sun_rays(
    painter: QPainter,
    center: QRectF,
    t: float,
    color: str = AMBER,
) -> None:
    """太阳光芒呼吸/旋转：围绕中心一圈短射线，随 t 缓慢转动。"""
    import math as _m
    painter.setPen(Qt.NoPen)
    cx = center.center().x()
    cy = center.center().y()
    radius = center.width() * 0.72
    for k in range(8):
        angle = _m.radians(k * 45 + t * 8.0)
        pulse = 1.0 + 0.15 * _m.sin(t * 1.6 + k * 0.8)
        x = cx + _m.cos(angle) * radius
        y = cy + _m.sin(angle) * radius
        size = max(1.0, 1.6 * pulse)
        painter.setBrush(_alpha(color, 0.65 + 0.3 * _m.sin(t * 1.6 + k * 0.8)))
        painter.drawRect(QRectF(round(x - size / 2), round(y - size / 2), size, size))


def _draw_cloud_drift(
    painter: QPainter,
    rect: QRectF,
    t: float,
    color: str = "#B3A78D",
) -> None:
    """云朵缓慢横向漂移：若干团像素云在区域内往返，营造「云在走」的活气。"""
    import math as _m
    painter.setPen(Qt.NoPen)
    for i in range(3):
        # 三团云，速度错开，横向上循环漂移
        speed = 2.0 + (i % 2) * 1.3
        phase = (t * speed + i * 40.0) % (rect.width() + 30.0) - 15.0
        x = rect.left() + phase
        y = rect.top() + rect.height() * (0.28 + 0.24 * i)
        drift = _m.sin(t * 0.7 + i * 1.7) * 1.5  # 上下轻微起伏
        alpha = 0.28 + 0.18 * _m.sin(t * 0.9 + i * 1.1)
        painter.setBrush(_alpha(color, alpha))
        # 一团云 = 三个方块拼成的「云」形状
        w = 7.0 + (i % 2) * 3.0
        painter.drawRect(QRectF(round(x), round(y + drift), w, 3.0))
        painter.drawRect(QRectF(round(x + w * 0.25), round(y + drift - 2.0), w * 0.6, 2.5))
        painter.drawRect(QRectF(round(x - w * 0.3), round(y + drift), w * 0.45, 2.0))


def _draw_temp_breath(
    painter: QPainter,
    rect: QRectF,
    t: float,
    temperature: str,
    font_size: float,
    color: str = "#F0E4C4",
) -> None:
    """温度数字呼吸：明暗随 t 缓慢起伏，让「现在几度」这一行有生命感。

    只是 alpha 的轻微脉动，不改变字形位置，绝不至于看花眼。
    """
    import math as _m
    breath = 0.88 + 0.12 * _m.sin(t * 1.1)
    painter.setFont(_mono(font_size, bold=True))
    painter.setPen(_alpha(color, breath))
    painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, temperature)


def _draw_trend_blink(
    painter: QPainter,
    rect: QRectF,
    t: float,
    color: str = "#C8924A",
) -> None:
    """趋势条末尾的「呼吸点」：一个随 t 明灭的小方点，示意「还在更新」。

    放在未来 3 天趋势条右上角，微弱的琥珀色闪烁，给底部注入一点动画。
    """
    import math as _m
    on = 0.5 + 0.5 * _m.sin(t * 2.0)
    painter.setPen(Qt.NoPen)
    painter.setBrush(_alpha(color, 0.25 + 0.55 * on))
    x = rect.right() - 8.0
    y = rect.top() + 2.0
    painter.drawRect(QRectF(round(x), round(y), 3.0, 3.0))


def draw_weather_screen(
    painter: QPainter,
    content: QRectF,
    report,
    city: str,
    now: float = 0.0,
) -> None:
    """在小电脑屏幕内容区画一版完整的天气详情（lever 拨到下档时用）。

    布局（content 约 102×74 逻辑像素，4:3 屏）：
    - 顶行：城市（左）· 天气问候语（右）
    - 中行：大像素图标（左，带天气动画）+ 温度大字 + 天气描述（右）
    - 底行：体感/湿度/风力三指标 + 未来 3 天迷你趋势条

    屏幕内文字一律固定磷光色；天气图标随 `now` 做雨滴/雪花/光芒动画。
    """
    if report is None or getattr(report, "current", None) is None:
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.setFont(_cjk(6.0))
        painter.setPen(_alpha(AMBER, 0.8))
        painter.drawText(
            content.adjusted(4, 0, -4, 0),
            Qt.AlignCenter,
            "暂无天气 · 去「天气」页填城市",
        )
        painter.restore()
        return

    current = report.current
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, False)

    if content.width() < 60 or content.height() < 50:
        draw_weather_badge(
            painter, content, current.icon,
            f"{current.temperature:.0f}°", city,
        )
        painter.restore()
        return

    icon_key = current.icon
    text = getattr(current, "text", "晴")
    _qfm = __import__("PySide6.QtGui", fromlist=["QFontMetricsF"]).QFontMetricsF
    temperature = f"{current.temperature:.0f}"
    apparent = f"{current.apparent:.0f}°"
    humidity = f"{current.humidity:.0f}%"
    wind = f"{current.wind_speed:.0f}km/h"

    # 更生动的展示语言
    mood = _weather_mood(icon_key)
    wind_desc = _wind_level(current.wind_speed)
    hum_desc = _humidity_desc(current.humidity)
    feel = _feel_tip(current.apparent)

    cw = content.width()
    ch = content.height()
    city_size = max(8.0, min(11.0, cw * 0.085))
    temp_size = max(17.0, min(22.0, cw * 0.19))     # 温度大字
    desc_size = max(7.5, min(9.5, cw * 0.078))      # 天气描述
    metric_size = max(6.0, min(8.0, cw * 0.062))    # 指标
    trend_size = max(5.5, min(7.0, cw * 0.058))     # 趋势条

    INK = "#F0E4C4"
    INK_DIM = "#B3A78D"
    AMBER_DIM = "#C8924A"

    # ---- 顶行：城市（左）· 问候语（右，只此一处） ----
    header_h = city_size + 3
    painter.setFont(_cjk(city_size))
    painter.setPen(_alpha(INK, 0.96))
    painter.drawText(
        QRectF(content.left() + 3, content.top() + 1, cw * 0.5, header_h),
        Qt.AlignLeft | Qt.AlignVCenter,
        city or "",
    )
    painter.setFont(_cjk(desc_size))
    painter.setPen(_alpha(AMBER, 0.9))
    painter.drawText(
        QRectF(content.left() + cw * 0.5, content.top() + 1, cw * 0.5 - 3, header_h),
        Qt.AlignRight | Qt.AlignVCenter,
        mood,
    )

    # ---- 主体区：左侧大图标（带动画），右侧温度大字 + 天气描述 + 三指标 ----
    body_top = content.top() + header_h
    body_bottom = content.bottom() - 14  # 底部 14px 留给趋势条
    body_h = body_bottom - body_top

    # 左侧图标：占左 40% 宽，居中，尽量大
    icon_w = cw * 0.40
    icon_side = min(body_h * 0.80, icon_w * 0.78, 30.0)
    icon_rect = QRectF(
        content.left() + (icon_w - icon_side) / 2,
        body_top + (body_h - icon_side) / 2,
        icon_side, icon_side,
    )
    draw_weather_icon(
        painter, icon_key, icon_rect,
        color=AMBER, sub_color=INK_DIM, ink_color=INK,
    )
    anim_zone = QRectF(icon_rect.left(), icon_rect.top(), icon_side, icon_side)
    if icon_key in ("rain", "drizzle", "storm"):
        _draw_rain_animation(painter, anim_zone, now)
    elif icon_key == "snow":
        _draw_snow_animation(painter, anim_zone, now)
    elif icon_key in ("sun", "moon"):
        _draw_sun_rays(painter, anim_zone, now)
    elif icon_key in ("cloud", "partly", "moon-partly", "fog"):
        _draw_cloud_drift(painter, anim_zone, now)

    # 右侧：温度大字 + 天气描述同一行（顶）+ 三指标（下）
    rx = content.left() + cw * 0.42
    rw = content.right() - rx - 2

    # 温度 + 天气情况：同一行（如「-2° 晴」）。温度用大等宽字，度号随后，
    # 天气描述紧跟在同一基线，用琥珀色中文小字，整体垂直居中。
    temp_y = body_top + 1
    painter.setFont(_mono(temp_size, bold=True))
    temp_w = _qfm(painter.font()).horizontalAdvance(temperature)
    # 温度数字呼吸：明暗随 now 缓慢脉动，比静态更生动
    _draw_temp_breath(
        painter,
        QRectF(rx, temp_y, temp_w + 1, temp_size + 2),
        now, temperature, temp_size,
    )
    # 度号：紧跟温度数字
    painter.setFont(_mono(temp_size * 0.5, bold=True))
    painter.setPen(_alpha(INK_DIM, 0.9))
    painter.drawText(
        QRectF(rx + temp_w + 1, temp_y + 1, 12, temp_size * 0.6),
        Qt.AlignLeft | Qt.AlignBottom,
        "°",
    )
    # 天气描述：跟在「-2°」之后同一行
    desc_x = rx + temp_w + 13
    painter.setFont(_cjk(desc_size))
    painter.setPen(_alpha(AMBER, 0.95))
    painter.drawText(
        QRectF(desc_x, temp_y, rw - (desc_x - rx), temp_size + 2),
        Qt.AlignLeft | Qt.AlignVCenter,
        text,
    )

    # 三行指标：标签（弱）+ 数值（强）+ 注记（琥珀小字），同一行紧凑排
    metrics_top = temp_y + temp_size + 3
    metrics_h = body_bottom - metrics_top
    row_h = max(7.0, metrics_h / 3.0)

    def _metric_row(y: float, h: float, label: str, value: str, note: str) -> None:
        # 标签（弱化，暗奶白，中文）
        painter.setFont(_cjk(metric_size))
        painter.setPen(_alpha(INK_DIM, 0.85))
        painter.drawText(
            QRectF(rx, y, rw * 0.30, h),
            Qt.AlignLeft | Qt.AlignVCenter,
            label,
        )
        # 数值（强化，亮奶白，等宽数字）
        val_font = _mono(metric_size, bold=True)
        painter.setFont(val_font)
        painter.setPen(_alpha(INK, 0.95))
        val_w = _qfm(val_font).horizontalAdvance(value)
        val_x = rx + rw * 0.30
        painter.drawText(
            QRectF(val_x, y, val_w + 1, h),
            Qt.AlignLeft | Qt.AlignVCenter,
            value,
        )
        # 注记（琥珀小字，中文，跟在数值后）
        if note:
            painter.setFont(_cjk(metric_size))
            painter.setPen(_alpha(AMBER_DIM, 0.9))
            painter.drawText(
                QRectF(val_x + val_w + 2, y, rw * 0.70 - val_w - 2, h),
                Qt.AlignLeft | Qt.AlignVCenter,
                note,
            )

    _metric_row(metrics_top, row_h, "体感", apparent, feel)
    _metric_row(metrics_top + row_h, row_h, "湿度", humidity, hum_desc)
    _metric_row(metrics_top + row_h * 2, row_h, "风力", wind, wind_desc)

    # ---- 底部通栏：未来 3 天迷你趋势（完整周几 · 图标 · 高温），横排一行 ----
    daily = getattr(report, "daily", None) or []
    if daily:
        days = daily[1:4]
        n = len(days)
        if n:
            slot_w = cw / n
            trend_top = content.bottom() - 13
            for index, d in enumerate(days):
                wd = getattr(d, "weekday", "") or ""
                x0 = content.left() + slot_w * index
                painter.setFont(_cjk(trend_size))
                painter.setPen(_alpha(AMBER, 0.95))
                painter.drawText(
                    QRectF(x0, trend_top, slot_w * 0.34, trend_size + 2),
                    Qt.AlignCenter | Qt.AlignVCenter,
                    wd,
                )
                mini = QRectF(x0 + slot_w * 0.34, trend_top - 1, 9, 9)
                draw_weather_icon(
                    painter, getattr(d, "icon", "sun"), mini,
                    color=AMBER, sub_color=INK_DIM, ink_color=INK,
                )
                painter.setFont(_mono(trend_size))
                painter.setPen(_alpha(INK, 0.95))
                painter.drawText(
                    QRectF(x0 + slot_w * 0.46, trend_top, slot_w * 0.50, trend_size + 2),
                    Qt.AlignLeft | Qt.AlignVCenter,
                    f"{getattr(d, 'temp_max', 0):.0f}°",
                )
            # 趋势条右上角的呼吸点：暗示「数据还在实时更新」，给底部加一点活气
            _draw_trend_blink(painter, QRectF(content.left(), trend_top, cw, trend_size + 2), now)

    painter.restore()


def draw_weather_badge(
    painter: QPainter,
    content: QRectF,
    icon_key: str,
    temperature: str,
    city: str,
    now: float = 0.0,
) -> None:
    """在小电脑屏幕右上角画一个清晰可读的天气角标：像素图标 + 温度 + 城市。

    lever 拨到上档（agent 监视）时，天气就用这个角标常驻右上角，
    不抢中间监视区的戏，但必须一眼能看清——所以：
    - 颜色一律用固定磷光色（显像管玻璃永远深色，不能跟外壳主题色走）；
    - 字号随屏宽自适应放大，别再用 5.5px 的小字；
    - 城市名走 _cjk（中文），温度走 _mono（数字）。
    """
    if not temperature and not city:
        return
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, False)

    cw = content.width()
    # 屏幕内固定磷光色
    INK = "#F0E4C4"
    INK_DIM = "#B3A78D"

    right = content.right()
    top = content.top()

    # 字号随屏宽自适应。城市和温度用接近的字号（同一视觉层级），
    # 别让地点小到和温度对比突兀；图标介于两者之间。
    temp_size = max(9.0, min(11.0, cw * 0.095))
    city_size = max(7.0, min(9.0, cw * 0.075))
    icon_side = max(10.0, min(13.0, cw * 0.11))

    # 温度：最右，最醒目
    temp_font = _mono(temp_size, bold=True)
    temp_metrics = __import__("PySide6.QtGui", fromlist=["QFontMetricsF"]).QFontMetricsF(temp_font)
    temp_w = temp_metrics.horizontalAdvance(temperature)
    temp_rect = QRectF(right - temp_w - 1, top + 1, temp_w, temp_size + 2)
    painter.setFont(temp_font)
    painter.setPen(_alpha(INK, 0.98))
    painter.drawText(temp_rect, Qt.AlignRight | Qt.AlignVCenter, temperature)

    # 图标：温度左边，放大到和文字等高
    icon_rect = QRectF(temp_rect.left() - icon_side - 2, top + 1, icon_side, icon_side)
    draw_weather_icon(
        painter, icon_key, icon_rect,
        color=AMBER, sub_color=INK_DIM, ink_color=INK,
    )

    # 城市：图标左边，中文走 _cjk，别再用 _mono（中文会缺字成方块）
    if city:
        city_font = _cjk(city_size)
        city_metrics = __import__("PySide6.QtGui", fromlist=["QFontMetricsF"]).QFontMetricsF(city_font)
        city_w = min(56.0, city_metrics.horizontalAdvance(city) + 4)
        painter.setFont(city_font)
        painter.setPen(_alpha(INK_DIM, 0.95))
        painter.drawText(
            QRectF(icon_rect.left() - city_w - 2, top + 1, city_w, icon_side),
            Qt.AlignRight | Qt.AlignVCenter,
            city,
        )

    painter.restore()
