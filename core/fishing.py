"""钓鱼指数：把天气数据翻译成「今天值不值得下杆、几点去」。

## 为什么这套东西比拍脑袋准

鱼是变温动物，开口与否受几个物理量支配。这里只用可量化、可解释的六项：

- **气压**（22%）：不只看高低，还看「过去 3 小时怎么变」和「未来 6 小时要怎么变」。
  锋前缓降（3h 降 1–4 hPa、未来 6h 仍在掉）鱼最活跃；急跌多伴暴风雨；
  回升则鱼口转淡；长期稳定高压鱼口一般。
- **时段**（24%）：日月大潮时刻 + 光线。月中天/月下中天（大潮）前后 1 小时最猛，
  月出月落（小潮）次之；日出日落前后光线转弱，鱼敢进浅水。这一项决定了
  「同一个天气，上午和下午分数能差多少」。
- **风**（16%）：2–4 m/s 起微浪、增溶氧最好；再按风向微调（北半球经验）。
- **云量**（13%）：四到八成云最佳；晴空光照强，鱼压底。
- **降水**（13%）：小雨增氧又遮光，加分；暴雨扣分。
- **水温**（12%）：用当日均温作代理——水温滞后于气温、一天内变化很小，
  拿瞬时气温当水温会把「午后热」误当成「水温高」。

温度还额外作为**门限因子**整体压分：太冷太热时，别的条件再好鱼也不开口。

**逐小时曲线**是这套算法的核心产出：把 24 小时的时段/云/雨/风逐一代入求分，
再从曲线里找出真正的黄金时段，而不是写死「日出日落」。所以你会看到
「06:00–08:00」这种具体建议。

权重、门限、文案都集中在文件顶部，想按自己那条河的口味调，改这里就行。
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .weather import DailyForecast, WeatherReport
from .water import Species, match_water, pool_by_mode, pool_for

# ---- 六因子权重，合计 1.00 ----------------------------------------------
# 手竿与路亚是两套逻辑，权重必须分开：
# - 手竿靠诱，水里有没有鱼、开不开口最重要 → 水温与气压压得更重，降水只影响漂相；
# - 路亚靠视觉追饵 → 水温（掠食鱼窗口窄）与「水色」权重更高，气压相对次要。
MODE_WEIGHTS = {
    "rod": {
        "time": 0.22,
        "pressure": 0.22,
        "wind": 0.14,
        "cloud": 0.14,
        "precip": 0.12,
        "water": 0.16,
    },
    "lure": {
        "time": 0.26,
        "pressure": 0.18,
        "wind": 0.12,
        "cloud": 0.10,
        "precip": 0.12,
        "water": 0.22,
    },
}
MODE_NAMES = {"rod": "手竿", "lure": "路亚"}

_NEW_MOON_EPOCH = 947182440.0   # 2000-01-06 18:14 UTC 的一次新月
_SYNODIC = 29.530588853         # 朔望月长度（天）

# 四级评分：分数下限 / 名称 / 诙谐别称 / 兜底一句话
# 档位按实际分布定：六项很少同时拉满，好天落在 80–95，平庸在 50 上下。
_GRADES = (
    (80, "爆护", "收杆手软", "天时地利，今天不下杆就是浪费。"),
    (66, "好口", "不虚此行", "条件对路，站水边都舒服。"),
    (52, "一般", "打发时间", "有口但不疯，耐心比饵更重要。"),
    (0, "空军预警", "回家躺着", "今天鱼也懒得起，去了大概率空军。"),
)


@dataclass
class FishingFactor:
    key: str
    label: str
    value_text: str
    ratio: float          # 0..1
    weight: float
    note: str

    @property
    def points(self) -> int:
        return int(round(self.ratio * self.weight * 100))


@dataclass
class FishingHour:
    label: str            # "16"
    score: int
    is_now: bool = False


@dataclass
class FishingWindow:
    label: str            # "黄金时段"
    start: str            # "06:00"
    end: str              # "08:00"
    score: int
    reason: str = ""


@dataclass
class FishingDay:
    date_label: str
    weekday: str
    score: int
    grade: str
    is_best: bool = False


@dataclass
class SpeciesFit:
    """某个鱼种今天的适配度，给面板的「今天该钓谁」用。"""

    name: str
    fit: int              # 0–100 适配度（不是出现概率）
    category: str
    layer: str
    tip: str
    note: str = ""
    nuisance: bool = False


@dataclass
class FishingReport:
    available: bool = False
    score: int = 0
    mode: str = "rod"
    grade: str = ""
    grade_note: str = ""
    headline: str = ""
    factors: List[FishingFactor] = field(default_factory=list)
    hours: List[FishingHour] = field(default_factory=list)
    windows: List[FishingWindow] = field(default_factory=list)
    days: List[FishingDay] = field(default_factory=list)
    best_index: int = -1
    chips: List[str] = field(default_factory=list)
    catch_text: str = ""
    moon_name: str = ""
    moon_illum: float = 0.0
    peak_label: str = ""
    peak_score: int = 0
    water_temp: float = 0.0
    pressure_trend: Optional[float] = None
    pressure_next6: Optional[float] = None
    water_name: str = ""
    water_desc: str = ""
    closed_notice: str = ""
    species: List[SpeciesFit] = field(default_factory=list)
    turbidity: float = 0.0


# ---------------------------------------------------------------------------
# 时间与天文
# ---------------------------------------------------------------------------


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _hour_dist(a: float, b: float) -> float:
    d = abs(a - b) % 24.0
    return min(d, 24.0 - d)


def moon_phase(timestamp: float) -> Tuple[str, float, float]:
    """返回 (月相名, 被照亮比例 0..1, 相位位置 0..1)。0=新月，0.5=满月。"""
    days = (timestamp - _NEW_MOON_EPOCH) / 86400.0
    pos = (days % _SYNODIC) / _SYNODIC
    illum = (1.0 - math.cos(2.0 * math.pi * pos)) / 2.0
    if pos < 0.02 or pos >= 0.98:
        name = "新月"
    elif pos < 0.23:
        name = "蛾眉月"
    elif pos < 0.28:
        name = "上弦月"
    elif pos < 0.48:
        name = "盈凸月"
    elif pos < 0.53:
        name = "满月"
    elif pos < 0.73:
        name = "亏凸月"
    elif pos < 0.78:
        name = "下弦月"
    else:
        name = "残月"
    return name, illum, pos


def solunar_periods(moon_pos: float) -> Dict[str, float]:
    """日月潮汐时刻（小时）。

    月亮每天比太阳晚约 50 分钟过中天，一个朔望月正好晚一整圈，
    所以「月中天 = 12:00 + 24h × 相位」：新月正午中天、上弦 18:00、满月午夜、
    下弦 06:00——与真实天象吻合，不需要天文库。
    """
    transit = (12.0 + 24.0 * moon_pos) % 24.0
    return {
        "transit": transit,                        # 月中天（大潮）
        "anti": (transit + 12.0) % 24.0,           # 月下中天（大潮）
        "rise": (transit - 6.0) % 24.0,            # 月出（小潮）
        "set": (transit + 6.0) % 24.0,             # 月落（小潮）
    }


def _solunar_ratio(hour: float, periods: Dict[str, float]) -> float:
    d_major = min(
        _hour_dist(hour, periods["transit"]), _hour_dist(hour, periods["anti"])
    )
    if d_major <= 1.0:
        major = 1.0 - 0.12 * d_major
    elif d_major <= 2.5:
        major = 0.80 - 0.10 * (d_major - 1.0)
    else:
        major = 0.52

    d_minor = min(_hour_dist(hour, periods["rise"]), _hour_dist(hour, periods["set"]))
    minor = (0.80 - 0.15 * d_minor) if d_minor <= 0.8 else 0.50
    return max(major, minor)


def _light_ratio(hour: float, sunrise_min: Optional[int], sunset_min: Optional[int]) -> float:
    """光线：晨昏两头最好，正午最差（鱼压底）。"""
    minutes = hour * 60.0
    if sunrise_min is not None and sunset_min is not None:
        if abs(minutes - sunrise_min) <= 72 or abs(minutes - sunset_min) <= 72:
            return 1.0
        if 11 * 60 <= minutes <= 14 * 60:
            return 0.48
        if minutes < sunrise_min - 90 or minutes > sunset_min + 90:
            return 0.72
        return 0.80
    return 0.75


def _minutes(iso: str) -> Optional[int]:
    """从 "2026-12-14T07:28" 取当天分钟数。"""
    try:
        return int(iso[11:13]) * 60 + int(iso[14:16])
    except (ValueError, IndexError):
        return None


def _fmt(minutes: float) -> str:
    m = int(round(minutes)) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


# ---------------------------------------------------------------------------
# 单因子评分
# ---------------------------------------------------------------------------


def _clarity_gate(turbidity: float) -> float:
    """路亚的水色门限：水一浑，视觉捕食就直接崩，不是扣几分的事。

    只对路亚生效——手竿靠味型和诱，浑水反而让鱼更敢靠边。
    """
    clarity = 1.0 - _clamp(turbidity / 12.0)
    if clarity >= 0.75:
        return 1.0
    if clarity >= 0.45:
        return 0.85
    if clarity >= 0.20:
        return 0.62
    return 0.45


def _temp_gate(temp: float, mode: str = "rod") -> float:
    """温度是「限制因子」而非普通加分项：太冷太热时，别的条件再好鱼也不开口。

    路亚的门槛比手竿严得多：掠食鱼（鱤、鳜、翘嘴）要水温够才追饵，
    而鲫鱼在 5℃ 还有口。所以同一个温度，两种玩法的判定完全不同。
    """
    if mode == "lure":
        if temp <= 5.0 or temp >= 34.0:
            return 0.45
        if temp <= 10.0 or temp >= 31.0:
            return 0.68
        if temp <= 14.0 or temp >= 29.0:
            return 0.85
        return 1.0
    if temp >= 36.0 or temp <= -2.0:
        return 0.66
    if temp >= 33.0 or temp <= 2.0:
        return 0.78
    if temp >= 30.0 or temp <= 6.0:
        return 0.90
    return 1.0


def _ratio_pressure(
    pressure: float, trend3: Optional[float], next6: Optional[float]
) -> Tuple[float, str, str]:
    if pressure <= 0:
        return 0.60, "—", "气压没取到"

    if 1005 <= pressure <= 1020:
        base, word = 0.74, "舒适"
    elif 995 <= pressure < 1005:
        base, word = 0.66, "偏低"
    elif 1020 < pressure <= 1028:
        base, word = 0.58, "偏高"
    elif pressure < 995:
        base, word = 0.46, "很低"
    else:
        base, word = 0.44, "很高"

    ratio = base
    bits: List[str] = []

    if trend3 is not None:
        if -4.0 <= trend3 <= -1.0:
            ratio += 0.20
            bits.append(f"3 小时降 {abs(trend3):.1f}")
        elif -1.0 < trend3 <= 0.4:
            ratio += 0.10
            bits.append(f"缓降 {abs(trend3):.1f}")
        elif -6.5 <= trend3 < -4.0:
            ratio += 0.05
            bits.append(f"降得偏快 {abs(trend3):.1f}")
        elif trend3 < -8.0:
            ratio -= 0.20
            bits.append(f"急跌 {abs(trend3):.1f}")
        elif trend3 > 2.0:
            ratio -= 0.12
            bits.append(f"回升 {trend3:+.1f}")
        else:
            bits.append("基本稳定")

    if next6 is not None:
        if -3.5 <= next6 <= -0.8:
            ratio += 0.10
            bits.append("还要掉")
        elif next6 < -5.0:
            ratio -= 0.12
            bits.append("要变天")
        elif next6 > 2.0:
            ratio -= 0.08
            bits.append("将回升")

    value = f"{pressure:.0f} hPa · {word}"
    note = "，".join(bits) if bits else "气压趋势样本不足"
    return _clamp(ratio), value, note


_DIR_SECTOR = ("北", "东北", "东", "东南", "南", "西南", "西", "西北")
# 北半球中纬度经验：东风系常伴稳定暖湿，西风系多与气压波动、闷热同来
_DIR_MOD = (1.00, 1.01, 1.04, 1.05, 1.00, 0.95, 0.95, 0.97)


def _wind_dir_edge(deg: float) -> Tuple[str, float]:
    sector = int(((deg + 22.5) % 360) // 45) % 8
    return _DIR_SECTOR[sector] + "风", _DIR_MOD[sector]


def _ratio_wind(speed: float, direction: Optional[float] = None) -> Tuple[float, str, str]:
    if 6.0 <= speed <= 15.0:
        ratio, word, note = 0.95, "微风", "起微浪、增溶氧，理想"
    elif 3.0 <= speed < 6.0:
        ratio, word, note = 0.74, "软风", "水面太静，鱼偏谨慎"
    elif 15.0 < speed <= 22.0:
        ratio, word, note = 0.62, "和风", "能钓，站背风"
    elif 22.0 < speed <= 30.0:
        ratio, word, note = 0.38, "风偏大", "抛投费劲，钓背风湾"
    elif speed > 30.0:
        ratio, word, note = 0.16, "大风", "别硬扛，安全第一"
    else:
        ratio, word, note = 0.45, "静风", "闷热无风，鱼浮头"

    if direction is not None and direction >= 0:
        dname, mod = _wind_dir_edge(direction)
        if abs(mod - 1.0) >= 0.03:
            note = f"{note}；{dname}略{'帮' if mod > 1 else '拖'}忙"
        ratio = _clamp(ratio * mod)
        value = f"{speed:.0f} km/h · {word} {dname}"
    else:
        value = f"{speed:.0f} km/h · {word}"
    return _clamp(ratio), value, note


def _ratio_cloud(cover: float) -> Tuple[float, str, str]:
    if 40.0 <= cover <= 80.0:
        return 0.95, f"{cover:.0f}% · 多云", "光照柔和，鱼敢靠边"
    if 80.0 < cover <= 96.0:
        return 0.80, f"{cover:.0f}% · 阴天", "光线偏暗，鱼口稳"
    if 20.0 <= cover < 40.0:
        return 0.74, f"{cover:.0f}% · 少云", "还行，正午略晒"
    if cover > 96.0:
        return 0.62, f"{cover:.0f}% · 全阴", "太暗，鱼的视觉线索少"
    return 0.52, f"{cover:.0f}% · 晴空", "光照强，鱼压底"


def _ratio_precip(mm: float, prob: float = 0.0) -> Tuple[float, str, str]:
    if 0.15 <= mm <= 2.2:
        return 0.95, f"{mm:.1f} mm · 小雨", "增氧又遮光，最好的天气之一"
    if mm <= 0.05:
        if prob >= 60.0:
            return 0.70, f"无雨（{prob:.0f}% 待下）", "云压着，鱼提前活跃"
        return 0.62, "无降水", "普通天气，靠时段找口"
    if mm <= 5.0:
        return 0.58, f"{mm:.1f} mm · 中雨", "能钓，注意水浑"
    if mm <= 10.0:
        return 0.34, f"{mm:.1f} mm · 大雨", "水浑流急，鱼靠边躲"
    return 0.16, f"{mm:.1f} mm · 暴雨", "别下水，等雨停"


def _ratio_water(temp: float) -> Tuple[float, str, str]:
    if 15.0 <= temp <= 25.0:
        return 0.95, f"{temp:.1f}℃ ≈ 适宜", "鱼的活跃温区，开口最积极"
    if 10.0 <= temp < 15.0 or 25.0 < temp <= 30.0:
        return 0.76, f"{temp:.1f}℃ ≈ 可钓", "略偏，往舒适水层找"
    if 5.0 <= temp < 10.0:
        return 0.55, f"{temp:.1f}℃ ≈ 偏冷", "代谢慢，放低节奏"
    if 30.0 < temp <= 34.0:
        return 0.55, f"{temp:.1f}℃ ≈ 偏热", "表层缺氧，鱼沉底"
    if 0.0 <= temp < 5.0:
        return 0.42, f"{temp:.1f}℃ ≈ 很冷", "只钓深水慢口"
    if temp > 34.0:
        return 0.34, f"{temp:.1f}℃ ≈ 很热", "鱼浮头不咬钩"
    return 0.30, f"{temp:.1f}℃ ≈ 严寒", "基本停口"


# ---------------------------------------------------------------------------
# 文案
# ---------------------------------------------------------------------------

_WEAK_LINES = {
    "pressure": (
        "气压往下出溜，鱼也跟着没精神——等它再掉一会儿反倒有戏。",
        "气压掉得比你的耐心还快，鱼这会儿只想躺着。",
    ),
    "wind": (
        "风大得能把帽子送走，鱼全缩在底下不露面。",
        "这风，抛投像放风筝；找个背风湾躲躲。",
    ),
    "cloud": (
        "太阳直晒，鱼躲进深水乘凉，你的漂会很安静。",
        "天太亮，鱼嫌晃眼——钓阴面吧。",
    ),
    "precip": (
        "雨下得太实在，水浑流急，鱼靠边也难找。",
        "暴雨天别下水，鱼没钓到先感冒。",
    ),
    "water": (
        "水凉得像刚从冰箱拿出来，鱼嘴基本焊死。",
        "水温不对，鱼连敷衍都懒得敷衍你。",
    ),
    "time": (
        "这个点属于鱼的午睡时间，你去了也就是喂蚊子。",
        "日月都不帮忙，鱼正在打盹。",
    ),
}

_STRONG_LINES = (
    "天时地利，今天不下杆就是浪费。",
    "气压在掉、云在压，鱼在等你下杆。",
    "这种天，竿子不湿都对不起自己。",
)

_MID_LINES = (
    "不算好也不算坏，属于『去了也行、不去也想』的一天。",
    "有口但不疯，耐心比饵更重要。",
    "可以一试，别抱爆护的幻想。",
)

_CATCH_TEXT = (
    (80, "3–6 条（手会抖）"),
    (66, "1–3 条"),
    (52, "0–2 条"),
    (0, "大概率 0 条（建议睡觉）"),
)


def _grade(score: int) -> Tuple[str, str, str]:
    for threshold, name, nick, line in _GRADES:
        if score >= threshold:
            return name, nick, line
    return "空军预警", "回家躺着", "今天鱼也懒得起，去了大概率空军。"


def _catch_text(score: int, mode: str = "rod") -> str:
    if mode == "lure":
        # 路亚的鱼获量少但个体大，用另一套话术
        for threshold, text in (
            (80, "1–3 条（有大的）"),
            (66, "1–2 条"),
            (52, "0–1 条"),
            (0, "挂底比中鱼多"),
        ):
            if score >= threshold:
                return text
        return "挂底比中鱼多"
    for threshold, text in _CATCH_TEXT:
        if score >= threshold:
            return text
    return "大概率 0 条（建议睡觉）"


# ---------------------------------------------------------------------------
# 逐小时曲线
# ---------------------------------------------------------------------------


def _hour_score(
    hour: float,
    *,
    mode: str = "rod",
    turbidity: float = 0.0,
    periods: Dict[str, float],
    sunrise_min: Optional[int],
    sunset_min: Optional[int],
    cloud: float,
    precip: float,
    precip_prob: float,
    wind: float,
    wind_dir: Optional[float],
    pressure_ratio: float,
    water_ratio: float,
    gate: float,
) -> Tuple[int, float]:
    """算某一小时的鱼口分。返回 (总分, 时间因子比例) 便于别处复用。"""
    weights = MODE_WEIGHTS.get(mode, MODE_WEIGHTS["rod"])
    solunar = _solunar_ratio(hour, periods)
    light = _light_ratio(hour, sunrise_min, sunset_min)
    time_ratio = 0.55 * solunar + 0.45 * light

    cloud_r, _, _ = _ratio_cloud(cloud)
    if mode == "lure":
        # 路亚的「降水」项换成水色：水一浑，视觉捕食就没戏
        clarity = 1.0 - _clamp((turbidity + precip * 3.0) / 12.0)
        rain_r = _clamp(0.30 + 0.70 * clarity)
    else:
        rain_r, _, _ = _ratio_precip(precip, precip_prob)
    wind_r, _, _ = _ratio_wind(wind, wind_dir)

    total = (
        time_ratio * weights["time"]
        + pressure_ratio * weights["pressure"]
        + wind_r * weights["wind"]
        + cloud_r * weights["cloud"]
        + rain_r * weights["precip"]
        + water_ratio * weights["water"]
    )
    return int(round(_clamp(total * gate) * 100)), time_ratio


def _windows_from_hours(hours: List[FishingHour]) -> List[FishingWindow]:
    """从曲线里找时段：以每个峰值为中心向两侧扩展，而不是卡阈值切连续段。

    卡阈值的问题是「全天都不错」时会切出一段 24 小时的窗口，起止时间还一样。
    以峰值为锚点、只向相邻小时扩展（最多各 2 小时、且不低于峰值 6 分），
    得到的是「15:00–18:00」这种真正能照着去的建议。
    """
    if not hours:
        return []
    used: set = set()
    windows: List[FishingWindow] = []
    order = sorted(range(len(hours)), key=lambda i: hours[i].score, reverse=True)
    # 只推荐未来 14 小时内能赶上的时段——跨到明天凌晨的建议没法照做
    order = [i for i in order if i <= 14]

    for anchor in order:
        if len(windows) >= 2:
            break
        if hours[anchor].score < 58:
            break            # 后面只会更低，没必要再看
        if anchor in used:
            continue         # 落在已选时段里，跳过而不是退出
        lo = hi = anchor
        floor = hours[anchor].score - 6
        while (
            lo - 1 >= 0
            and (lo - 1) not in used
            and hours[lo - 1].score >= floor
            and anchor - lo < 2
        ):
            lo -= 1
        while (
            hi + 1 < len(hours)
            and (hi + 1) not in used
            and hours[hi + 1].score >= floor
            and hi - anchor < 2
        ):
            hi += 1
        for i in range(lo, hi + 1):
            used.add(i)
        peak = hours[anchor].score
        windows.append(
            FishingWindow(
                label="黄金时段" if peak >= 70 else "可钓时段",
                start=_fmt(int(hours[lo].label) * 60),
                end=_fmt((int(hours[hi].label) + 1) * 60),
                score=peak,
                reason="日月与光线叠加" if peak >= 78 else "",
            )
        )

    windows.sort(key=lambda w: w.start)
    return windows


def _day_score(day: DailyForecast, timestamp: float) -> int:
    """未来某天的简化评分：只用逐日可得字段 + 日月。"""
    mid = (day.temp_max + day.temp_min) / 2.0
    water_r, _, _ = _ratio_water(mid)

    if 35.0 <= day.precip_prob <= 70.0:
        rain_r = 0.85
    elif day.precip_prob < 35.0:
        rain_r = 0.62
    elif day.precip_prob <= 85.0:
        rain_r = 0.60
    else:
        rain_r = 0.30

    wind_r, _, _ = _ratio_wind(day.wind_max)
    periods = solunar_periods(moon_phase(timestamp)[2])
    solunar_strength = _solunar_ratio(periods["transit"], periods)

    total = water_r * 0.32 + rain_r * 0.22 + wind_r * 0.24 + solunar_strength * 0.22
    return int(round(_clamp(total * _temp_gate(mid)) * 100))


def _day_timestamp(date_text: str) -> float:
    try:
        return time.mktime(time.strptime(date_text, "%Y-%m-%d"))
    except (ValueError, TypeError):
        return time.time()


def _chips(
    water: float, precip: float, wind: float, cloud: float, mode: str = "rod", turbidity: float = 0.0
) -> List[str]:
    """给点能直接照做的东西。手竿给饵和钓位，路亚给饵型和收法——两套完全不同。"""
    if mode == "lure":
        out: List[str] = []
        if water < 14.0:
            out += ["软虫", "慢收", "钓底"]
        elif water >= 20.0:
            out += ["亮片", "米诺", "中层快收"]
        else:
            out += ["小米诺", "慢收", "钓浅滩"]
        if turbidity >= 5.0:
            out += ["大克重", "带响珠", "钓近边"]
        elif cloud < 20.0:
            out += ["自然色", "细线", "远投"]
        if wind >= 22.0:
            out += ["重饵", "背风"]
        if not out:
            out = ["亮片", "钓结构", "慢收"]
    else:
        out = []
        if water < 8.0:
            out += ["红虫", "蚯蚓", "钓深水"]
        elif water > 28.0:
            out += ["清淡饵", "钓深水", "早晚出杆"]
        if precip >= 0.2:
            out += ["入水口", "钓近岸"]
        if wind >= 22.0:
            out += ["背风湾", "重铅"]
        if cloud < 20.0:
            out += ["钓阴面", "钓远"]
        if not out:
            out = ["商品饵", "常规钓位", "钓深浅交界"]

    seen = set()
    uniq = [c for c in out if not (c in seen or seen.add(c))]
    filler = ("亮片", "钓结构", "慢收") if mode == "lure" else ("商品饵", "钓深浅交界", "早晚出杆")
    for extra in filler:
        if len(uniq) >= 3:
            break
        if extra not in uniq:
            uniq.append(extra)
    return uniq[:4]


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------


def _temp_fit(temp: float, span: Tuple[float, float, float, float]) -> float:
    """水温对某个鱼种的适配度：舒适区间给满分，两端线性衰减。"""
    lo, best_lo, best_hi, hi = span
    if temp < lo or temp > hi:
        return 0.05
    if best_lo <= temp <= best_hi:
        return 1.0
    if temp < best_lo:
        return _clamp(0.05 + 0.95 * (temp - lo) / max(0.1, best_lo - lo))
    return _clamp(0.05 + 0.95 * (hi - temp) / max(0.1, hi - best_hi))


def _rank_species(
    pool: List[Species],
    mode: str,
    *,
    water_temp: float,
    cloud: float,
    turbidity: float,
    now_hour: float,
    sunrise_min: Optional[int],
    sunset_min: Optional[int],
) -> List[SpeciesFit]:
    """按「水温 50% + 时段 25% + 天气 25%」给鱼种排适配度。

    这是可解释的匹配，不是黑箱：每个权重都能指着一条钓鱼常识说明白。
    """
    minutes = now_hour * 60.0
    near_edge = False
    if sunrise_min is not None and sunset_min is not None:
        near_edge = abs(minutes - sunrise_min) <= 90 or abs(minutes - sunset_min) <= 90
    is_night = near_edge is False and sunrise_min is not None and sunset_min is not None and (
        minutes < sunrise_min - 60 or minutes > sunset_min + 60
    )

    out: List[SpeciesFit] = []
    for index, sp in enumerate(pool_by_mode(pool, mode)):
        t_fit = _temp_fit(water_temp, sp.temp)

        if sp.dawn_dusk:
            time_fit = 1.0 if near_edge else 0.55
        elif sp.nocturnal:
            time_fit = 1.0 if is_night else 0.45
        else:
            time_fit = 0.85

        w_fit = 0.70
        if sp.overcast and cloud >= 50.0:
            w_fit += 0.14
        if sp.turbid and turbidity >= 4.0:
            w_fit += 0.14
        if sp.hardy and water_temp >= 27.0:
            w_fit += 0.10
        w_fit = _clamp(w_fit)

        # 常见度微调：流域基线池是按常见程度排的，靠前的鱼在当地更普遍。
        common = max(0.0, (6 - index) / 100.0)
        # 路亚的目标就是掠食鱼，其中大个体「正经目标鱼」再抬一档；小杂鱼一律降权
        if mode == "lure":
            if sp.trophy:
                common += 0.08
            elif sp.category == "掠食":
                common += 0.04
        if sp.nuisance:
            common -= 0.15

        fit = int(round(_clamp(t_fit * 0.50 + time_fit * 0.25 + w_fit * 0.25 + common) * 100))
        out.append(
            SpeciesFit(
                name=sp.name,
                fit=fit,
                category=sp.category,
                layer=sp.layer,
                tip=sp.tip(mode),
                note=sp.note,
                nuisance=sp.nuisance,
            )
        )
    out.sort(key=lambda s: s.fit, reverse=True)

    # 优先给正经目标鱼；只剩小杂鱼时才退而求其次，并如实标出来
    primary = [s for s in out if not s.nuisance]
    if len(primary) >= 2:
        return primary[:3]
    return (primary + [s for s in out if s.nuisance])[:3]


def evaluate(
    report: Optional[WeatherReport], water_name: str = "", mode: str = "rod"
) -> FishingReport:
    """把一份天气报告算成钓鱼建议。

    water_name：钓点水体名（如「永定河」），留空则按坐标推断流域；
    mode："rod" 手竿 / "lure" 路亚——两套权重、两套温度门限、两套鱼种池。
    数据不全时返回 available=False。
    """
    if report is None or report.current is None:
        return FishingReport(available=False)
    mode = mode if mode in MODE_WEIGHTS else "rod"
    weights = MODE_WEIGHTS[mode]

    current = report.current
    now = report.fetched_at or time.time()
    moon_name, moon_illum, moon_pos = moon_phase(now)
    periods = solunar_periods(moon_pos)

    today = report.daily[0] if report.daily else None
    sunrise_min = _minutes(today.sunrise) if today else None
    sunset_min = _minutes(today.sunset) if today else None

    # 水体 → 鱼种池；未指定就按坐标推流域
    body = match_water(water_name) if water_name else None
    pool, water_desc, closed_notice = pool_for(body, report.latitude, report.longitude)

    # 水温用当日均温作代理：水温滞后于气温，一天内几乎不变
    if today is not None and today.temp_max > today.temp_min:
        water_temp = (today.temp_max + today.temp_min) / 2.0
    else:
        water_temp = current.temperature

    # 浑浊度代理：今日累计降水 + 此刻降水（路亚的关键变量）
    turbidity = current.precipitation * 2.0
    if today is not None:
        turbidity += max(0.0, today.precip_sum)

    gate = _temp_gate(water_temp, mode)
    if mode == "lure":
        gate *= _clarity_gate(turbidity)   # 浑水对路亚是断崖，单独再压一道
    p_ratio, p_text, p_note = _ratio_pressure(
        current.pressure, report.pressure_trend, report.pressure_next6
    )
    water_ratio, water_text, water_note = _ratio_water(water_temp)

    local = time.localtime(now)
    now_hour = local.tm_hour + local.tm_min / 60.0

    # ---- 逐小时曲线 ----
    hours: List[FishingHour] = []
    for index, item in enumerate(report.hourly[:24]):
        if item.time:
            try:
                hour = int(item.time[11:13])
            except (ValueError, IndexError):
                hour = int(item.hour or 12)
        else:
            hour = (int(now_hour) + index) % 24
        value, _ = _hour_score(
            float(hour),
            mode=mode,
            turbidity=turbidity,
            periods=periods,
            sunrise_min=sunrise_min,
            sunset_min=sunset_min,
            cloud=item.cloud_cover,
            precip=item.precip,
            precip_prob=item.precip_prob,
            wind=item.wind_speed,
            wind_dir=item.wind_dir or None,
            pressure_ratio=p_ratio,
            water_ratio=water_ratio,
            gate=gate,
        )
        hours.append(FishingHour(label=f"{hour:02d}", score=value, is_now=(index == 0)))

    if hours:
        score = hours[0].score                        # 现在这一小时
        peak_index = max(range(len(hours)), key=lambda i: hours[i].score)
        peak_score = hours[peak_index].score
        peak_label = f"{hours[peak_index].label}:00"
    else:
        # 没有逐小时数据就退回「此刻」单点估算
        value, _ = _hour_score(
            now_hour,
            mode=mode,
            turbidity=turbidity,
            periods=periods,
            sunrise_min=sunrise_min,
            sunset_min=sunset_min,
            cloud=current.cloud_cover,
            precip=current.precipitation,
            precip_prob=0.0,
            wind=current.wind_speed,
            wind_dir=current.wind_dir or None,
            pressure_ratio=p_ratio,
            water_ratio=water_ratio,
            gate=gate,
        )
        score, peak_score, peak_label = value, value, _fmt(now_hour * 60)

    grade, grade_note, default_line = _grade(score)

    # ---- 六因子明细（展示「此刻」的状态）----
    solunar_now = _solunar_ratio(now_hour, periods)
    light_now = _light_ratio(now_hour, sunrise_min, sunset_min)
    time_ratio_now = 0.55 * solunar_now + 0.45 * light_now
    c_ratio, c_text, c_note = _ratio_cloud(current.cloud_cover)
    w_ratio, w_text, w_note = _ratio_wind(current.wind_speed, current.wind_dir or None)

    if mode == "lure":
        # 路亚看水色不看降水量：水浑了视觉捕食直接失效
        clarity = 1.0 - _clamp(turbidity / 12.0)
        r_ratio = _clamp(0.30 + 0.70 * clarity)
        if clarity >= 0.75:
            r_text, r_note = "清澈 · 能见度好", "路亚最怕浑水，这个水色可以放心抛"
        elif clarity >= 0.45:
            r_text, r_note = "微浑 · 还能钓", "鱼看得见饵，但要多给一点反应时间"
        else:
            r_text, r_note = "浑浊 · 很难", "水一浑，追饵的鱼基本看不见东西"
    else:
        r_ratio, r_text, r_note = _ratio_precip(current.precipitation)
        if turbidity >= 5.0:
            r_ratio = _clamp(r_ratio + 0.05)
            r_note = f"{r_note}；水略浑，鱼警惕性反而低"

    if solunar_now >= 0.85:
        time_word = "大潮时刻"
    elif solunar_now >= 0.65:
        time_word = "小潮时刻"
    else:
        time_word = "平潮"
    time_text = f"{moon_name} · {time_word}"
    time_note = "日月正当时，鱼最敢开口" if solunar_now >= 0.85 else "非大潮，靠光线补"

    factors = [
        FishingFactor("pressure", "气压", p_text, p_ratio, weights["pressure"], p_note),
        FishingFactor("time", "时段", time_text, time_ratio_now, weights["time"], time_note),
        FishingFactor("wind", "风力", w_text, w_ratio, weights["wind"], w_note),
        FishingFactor("cloud", "云量", c_text, c_ratio, weights["cloud"], c_note),
        FishingFactor(
            "precip", "水色" if mode == "lure" else "降水", r_text, r_ratio,
            weights["precip"], r_note,
        ),
        FishingFactor("water", "水温", water_text, water_ratio, weights["water"], water_note),
    ]

    # ---- 一句结论：档位必须与评级一致，否则会出现「空军预警 + 不算好也不算坏」----
    if score >= 66:
        headline = _STRONG_LINES[score % len(_STRONG_LINES)]
        if score < 80:
            headline = _STRONG_LINES[(score + 1) % len(_STRONG_LINES)]
    elif score >= 52:
        headline = _MID_LINES[score % len(_MID_LINES)]
    else:
        weakest = min(factors, key=lambda f: f.ratio * f.weight)
        bank = _WEAK_LINES.get(weakest.key)
        headline = bank[score % len(bank)] if bank else default_line

    # ---- 未来 7 天：今天那格复用实时分，避免「仪表高、最佳日却推今天低分」----
    days: List[FishingDay] = []
    best_index, best_score = -1, -1
    for index, day in enumerate(report.daily[:7]):
        value = score if index == 0 else _day_score(day, _day_timestamp(day.date))
        day_grade, _, _ = _grade(value)
        days.append(FishingDay(day.date_label, day.weekday, value, day_grade))
        if value > best_score:
            best_index, best_score = index, value
    if 0 <= best_index < len(days):
        days[best_index].is_best = True

    # ---- 今天该钓谁：按水体鱼种池 × 当下条件排适配度 ----
    species = _rank_species(
        pool,
        mode,
        water_temp=water_temp,
        cloud=current.cloud_cover,
        turbidity=turbidity,
        now_hour=now_hour,
        sunrise_min=sunrise_min,
        sunset_min=sunset_min,
    )

    # 路亚没有目标鱼就别硬推「今天该钓谁」
    if mode == "lure" and not species:
        closed_notice = closed_notice or "这片水域没有路亚目标鱼，换手竿更实际"

    return FishingReport(
        available=True,
        score=score,
        mode=mode,
        grade=grade,
        grade_note=grade_note,
        headline=headline,
        factors=factors,
        hours=hours,
        windows=_windows_from_hours(hours),
        days=days,
        best_index=best_index,
        chips=_chips(
            water_temp, current.precipitation, current.wind_speed, current.cloud_cover,
            mode, turbidity,
        ),
        catch_text=_catch_text(score, mode),
        moon_name=moon_name,
        moon_illum=moon_illum,
        peak_label=peak_label,
        peak_score=peak_score,
        water_temp=water_temp,
        pressure_trend=report.pressure_trend,
        pressure_next6=report.pressure_next6,
        water_name=body.name if body else "",
        water_desc=water_desc,
        closed_notice=closed_notice,
        species=species,
        turbidity=turbidity,
    )
