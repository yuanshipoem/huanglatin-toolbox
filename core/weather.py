"""天气数据层：Open-Meteo 免 key 接口 + 本地缓存。

为什么选 Open-Meteo：
- 不需要注册、不需要 API key、不需要信用卡，直接 HTTP GET 就能用；
- 非商业用途每天 1 万次请求，个人工具箱完全够用；
- 数据来自各国官方气象局（含中国 CMA），准确度有保障。

两个接口都是免 key 的，这里用标准库 urllib 取数，不引入第三方 requests：

1. 地理编码（城市名 → 经纬度）：
   https://geocoding-api.open-meteo.com/v1/search?name=上海&count=1&language=zh

2. 天气（经纬度 → 当前 / 逐小时 / 逐日）：
   https://api.open-meteo.com/v1/forecast?latitude=..&longitude=..
     &current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m
     &hourly=temperature_2m,weather_code
     &daily=weather_code,temperature_2m_max,temperature_2m_min
     &timezone=auto

Open-Meteo 返回的是「数值型」天气（温度、湿度、风速、WMO weather_code），
没有「晴 / 多云」这种中文文案，所以这里把 WMO weather_code 映射成中文描述
+ 像素图标 key，界面据此渲染。
"""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .models import APP_VERSION
from .storage import atomic_write_json, read_json_object

# 取数超时：天气接口偶发抖动，宁可快速失败用缓存兜底，也别让 UI 卡住
TIMEOUT = 8.0

# 缓存多久刷新一次（秒）。天气半小时变一次才合理，太勤反而徒增请求。
CACHE_TTL = 30 * 60

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"


# ---------------------------------------------------------------------------
# WMO 天气代码 → 中文描述 + 像素图标 key
# ---------------------------------------------------------------------------
# 图标 key 与 ui/weather_art.py 里实现的名字一一对应。
_WMO_TEXT: Dict[int, Tuple[str, str]] = {
    0: ("晴", "sun"),
    1: ("大致晴朗", "sun"),
    2: ("多云", "partly"),
    3: ("阴", "cloud"),
    45: ("雾", "fog"),
    48: ("雾凇", "fog"),
    51: ("毛毛雨", "drizzle"),
    53: ("毛毛雨", "drizzle"),
    55: ("毛毛雨", "drizzle"),
    56: ("冻毛毛雨", "drizzle"),
    57: ("冻毛毛雨", "drizzle"),
    61: ("小雨", "rain"),
    63: ("中雨", "rain"),
    65: ("大雨", "rain"),
    66: ("冻雨", "rain"),
    67: ("冻雨", "rain"),
    71: ("小雪", "snow"),
    73: ("中雪", "snow"),
    75: ("大雪", "snow"),
    77: ("米雪", "snow"),
    80: ("阵雨", "rain"),
    81: ("阵雨", "rain"),
    82: ("强阵雨", "rain"),
    85: ("阵雪", "snow"),
    86: ("强阵雪", "snow"),
    95: ("雷暴", "storm"),
    96: ("雷暴伴冰雹", "storm"),
    99: ("强雷暴伴冰雹", "storm"),
}


def weather_text(code: int) -> str:
    """WMO 代码 → 中文描述；未知代码给「未知」。"""
    return _WMO_TEXT.get(int(code), ("未知", "cloud"))[0]


def weather_icon(code: int, night: bool = False) -> str:
    """WMO 代码 → 像素图标 key；晴天在夜间切月亮。"""
    key = _WMO_TEXT.get(int(code), ("未知", "cloud"))[1]
    if key == "sun" and night:
        return "moon"
    if key == "partly" and night:
        return "moon-partly"
    return key


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------


@dataclass
class CurrentWeather:
    temperature: float = 0.0        # 2m 气温 ℃
    apparent: float = 0.0           # 体感温度 ℃
    humidity: float = 0.0           # 相对湿度 %
    wind_speed: float = 0.0         # 10m 风速 km/h
    code: int = 0                   # WMO 天气代码
    time: str = ""                  # ISO 时间
    pressure: float = 0.0           # 海平面气压 hPa
    cloud_cover: float = 0.0        # 云量 %
    precipitation: float = 0.0      # 当前降水 mm/h
    wind_dir: float = 0.0           # 10m 风向（度，0=北，90=东）

    @property
    def text(self) -> str:
        return weather_text(self.code)

    @property
    def icon(self) -> str:
        return weather_icon(self.code, self._is_night())

    def _is_night(self) -> bool:
        """按本地时间粗判昼夜：6 点到 18 点算白天。"""
        try:
            hour = time.localtime().tm_hour
        except (OSError, ValueError):
            hour = 12
        return hour < 6 or hour >= 18


@dataclass
class DailyForecast:
    date: str = ""                  # YYYY-MM-DD
    code: int = 0
    temp_max: float = 0.0
    temp_min: float = 0.0
    precip_prob: float = 0.0        # 最大降水概率 %
    precip_sum: float = 0.0         # 降水量 mm
    wind_max: float = 0.0           # 最大风速 km/h
    uv_index: float = 0.0           # 最大紫外线指数
    sunrise: str = ""               # ISO 时间，如 2026-12-13T07:27
    sunset: str = ""                # ISO 时间，如 2026-12-13T16:51

    @property
    def date_label(self) -> str:
        """月/日短标签，如 12/13。"""
        parts = (self.date or "").split("-")
        return f"{parts[1]}/{parts[2]}" if len(parts) >= 3 else self.date[5:]

    @property
    def sunrise_label(self) -> str:
        return (self.sunrise or "")[11:16] or "—"

    @property
    def sunset_label(self) -> str:
        return (self.sunset or "")[11:16] or "—"

    @property
    def temp_span(self) -> float:
        return max(0.0, self.temp_max - self.temp_min)

    @property
    def text(self) -> str:
        return weather_text(self.code)

    @property
    def icon(self) -> str:
        return weather_icon(self.code, False)

    @property
    def weekday(self) -> str:
        """今天 / 明天 / 周几。"""
        try:
            moment = time.strptime(self.date, "%Y-%m-%d")
            today = time.localtime()
            target = time.localtime(time.mktime(moment))
            if (today.tm_year, today.tm_yday) == (target.tm_year, target.tm_yday):
                return "今天"
            tomorrow = time.localtime(time.time() + 86400)
            if (tomorrow.tm_year, tomorrow.tm_yday) == (target.tm_year, target.tm_yday):
                return "明天"
            return ("周一", "周二", "周三", "周四", "周五", "周六", "周日")[target.tm_wday]
        except (ValueError, OSError):
            return self.date[5:]


@dataclass
class HourlyForecast:
    hour: str = ""                  # "14" 之类的小时标签
    temperature: float = 0.0
    code: int = 0
    time: str = ""                  # ISO 时间，钓鱼逐小时评分要按真实时刻对齐日月
    pressure: float = 0.0           # 海平面气压 hPa
    cloud_cover: float = 0.0        # 云量 %
    precip: float = 0.0             # 降水量 mm
    precip_prob: float = 0.0        # 降水概率 %
    wind_speed: float = 0.0         # 风速 km/h
    wind_dir: float = 0.0           # 风向（度）

    @property
    def text(self) -> str:
        return weather_text(self.code)

    @property
    def icon(self) -> str:
        return weather_icon(self.code, self._is_night())

    def _is_night(self) -> bool:
        try:
            value = int(self.hour or "12")
        except ValueError:
            value = 12
        return value < 6 or value >= 18


@dataclass
class WeatherReport:
    """一次完整的天气结果，供界面直接渲染。"""

    city: str = ""
    latitude: float = 0.0
    longitude: float = 0.0
    fetched_at: float = 0.0          # 取数成功时间戳
    current: Optional[CurrentWeather] = None
    daily: List[DailyForecast] = field(default_factory=list)
    hourly: List[HourlyForecast] = field(default_factory=list)
    source: str = ""                 # "network" | "cache"
    fallback_note: str = ""          # 缓存兜底说明：查不到/断网时必须显式告知，禁止静默伪装
    pressure_trend: Optional[float] = None  # 近 3 小时气压变化 hPa；样本不足时为 None（不要伪装成 0=稳定）
    pressure_next6: Optional[float] = None  # 未来 6 小时气压变化 hPa；<0 表示还在掉（锋前，鱼口好）

    @property
    def is_stale(self) -> bool:
        return time.time() - self.fetched_at > CACHE_TTL

    @property
    def age_text(self) -> str:
        """「刚刚」「X 分钟前」，界面用来提示数据新鲜度。"""
        minutes = int((time.time() - self.fetched_at) // 60)
        if minutes < 1:
            return "刚刚"
        if minutes < 60:
            return f"{minutes} 分钟前"
        hours = minutes // 60
        return f"{hours} 小时前"


# ---------------------------------------------------------------------------
# 取数与缓存
# ---------------------------------------------------------------------------


def _http_json(url: str) -> Dict[str, Any]:
    """GET 一个 JSON 接口，返回解析后的对象。失败抛异常，由上层兜底。"""
    request = urllib.request.Request(
        url, headers={"User-Agent": f"huanglatin-toolbox/{APP_VERSION}"}
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("接口返回了非对象结构")
    return data


# 行政后缀：Open-Meteo 地名库收录不一致——「泸州」查不到但「泸州市」有，
# 「房山区」查不到但「房山」有。查询前剥离这些后缀，命中率显著提高。
_ADMIN_SUFFIXES = ("特别行政区", "自治区", "自治州", "地区", "地区", "市", "区", "县", "省")


def _display_name(result: Dict[str, Any], fallback: str) -> str:
    """把地理编码结果转成给用户看的地名，带省级归属以消歧。"""
    name = str(result.get("name") or result.get("admin1") or fallback)
    admin1 = str(result.get("admin1") or "")
    country = str(result.get("country") or "")
    # 国外城市带国家名；国内带上省级归属，避免「朝阳」这类同名歧义
    if country and country not in ("中国",):
        return f"{name}·{country}"
    if admin1 and admin1 != name:
        return f"{admin1}·{name}"
    return name


def _geocode_once(name: str, count: int) -> List[Dict[str, Any]]:
    """单次地理编码请求，返回原始结果列表。"""
    query = urllib.parse.urlencode(
        {"name": name, "count": count, "language": "zh", "format": "json"}
    )
    data = _http_json(f"{GEOCODE_URL}?{query}")
    results = data.get("results") or []
    return [r for r in results if isinstance(r, dict)]


def _strip_admin_suffix(name: str) -> str:
    """剥离尾部行政后缀：房山区 → 房山，泸州市 → 泸州。"""
    for suffix in _ADMIN_SUFFIXES:
        if name.endswith(suffix) and len(name) > len(suffix):
            return name[: -len(suffix)]
    return name


def geocode_candidates(city: str, count: int = 8) -> List[Dict[str, str]]:
    """地理编码候选列表，按多策略兜底。

    策略顺序（命中即返回，避免无谓请求）：
      1. 原始输入（去首尾空白、把「- / ·」分隔的省市拆出末段）；
      2. 剥离行政后缀（房山区 → 房山）；
      3. 补「市」后缀（泸州 → 泸州市）。

    返回每项含 lat/lon/name，name 已消歧。全程失败返回空列表。
    """
    raw = (city or "").strip()
    if not raw:
        return []
    # 「北京-房山区」「四川 / 泸州」→ 用最后一段作主查询词
    core = raw.replace("—", "-").replace("/", "-").split("-")[-1].strip()
    variants = [core]
    stripped = _strip_admin_suffix(core)
    if stripped and stripped != core:
        variants.append(stripped)
    with_city = f"{stripped or core}市"
    if with_city not in variants:
        variants.append(with_city)

    seen: set[str] = set()
    out: List[Dict[str, str]] = []
    for variant in variants:
        for item in _geocode_once(variant, count):
            lat = float(item.get("latitude", 0))
            lon = float(item.get("longitude", 0))
            key = f"{lat:.4f}:{lon:.4f}"
            if key in seen:
                continue
            seen.add(key)
            out.append(
                {
                    "lat": str(lat),
                    "lon": str(lon),
                    "name": _display_name(item, variant),
                }
            )
        if out:
            break  # 首个有效策略就够，不再发请求
    return out


def geocode(city: str) -> Optional[Tuple[float, float, str]]:
    """城市名 → (纬度, 经度, 规范化地名)。找不到返回 None。

    保留原签名供既有调用方使用；内部走多策略候选，取第一个。
    """
    candidates = geocode_candidates(city, count=1)
    if not candidates:
        return None
    first = candidates[0]
    return float(first["lat"]), float(first["lon"]), first["name"]


def fetch_forecast(lat: float, lon: float) -> WeatherReport:
    """按经纬度取当前 + 逐小时 + 逐日预报。"""
    params = urllib.parse.urlencode(
        {
            "latitude": f"{lat:.4f}",
            "longitude": f"{lon:.4f}",
            "current": (
                "temperature_2m,relative_humidity_2m,apparent_temperature,"
                "weather_code,wind_speed_10m,wind_direction_10m,"
                "surface_pressure,cloud_cover,precipitation"
            ),
            "hourly": (
                "temperature_2m,weather_code,surface_pressure,cloud_cover,"
                "precipitation,precipitation_probability,"
                "wind_speed_10m,wind_direction_10m"
            ),
            "daily": (
                "weather_code,temperature_2m_max,temperature_2m_min,"
                "precipitation_probability_max,precipitation_sum,"
                "wind_speed_10m_max,uv_index_max,sunrise,sunset"
            ),
            "timezone": "auto",
            "forecast_days": 7,
        }
    )
    data = _http_json(f"{FORECAST_URL}?{params}")

    current_raw = data.get("current") or {}
    current = CurrentWeather(
        temperature=float(current_raw.get("temperature_2m", 0)),
        apparent=float(current_raw.get("apparent_temperature", 0)),
        humidity=float(current_raw.get("relative_humidity_2m", 0)),
        wind_speed=float(current_raw.get("wind_speed_10m", 0)),
        code=int(current_raw.get("weather_code", 0)),
        time=str(current_raw.get("time", "")),
        pressure=float(current_raw.get("surface_pressure", 0) or 0),
        cloud_cover=float(current_raw.get("cloud_cover", 0) or 0),
        precipitation=float(current_raw.get("precipitation", 0) or 0),
        wind_dir=float(current_raw.get("wind_direction_10m", 0) or 0),
    )

    daily = []
    daily_raw = data.get("daily") or {}

    def _at(key: str, index: int, cast, default):
        """安全取逐日数组的第 index 项；缺字段/缺项时回落默认值。"""
        seq = daily_raw.get(key) or []
        try:
            return cast(seq[index]) if index < len(seq) else default
        except (TypeError, ValueError):
            return default

    days = daily_raw.get("time") or []
    for index in range(min(len(days), 7)):
        daily.append(
            DailyForecast(
                date=str(days[index]),
                code=_at("weather_code", index, int, 0),
                temp_max=_at("temperature_2m_max", index, float, 0.0),
                temp_min=_at("temperature_2m_min", index, float, 0.0),
                precip_prob=_at("precipitation_probability_max", index, float, 0.0),
                precip_sum=_at("precipitation_sum", index, float, 0.0),
                wind_max=_at("wind_speed_10m_max", index, float, 0.0),
                uv_index=_at("uv_index_max", index, float, 0.0),
                sunrise=_at("sunrise", index, str, ""),
                sunset=_at("sunset", index, str, ""),
            )
        )

    # 逐小时：只取「从现在起」的最近 24 小时，界面按今天逐小时展示
    hourly = []
    hourly_raw = data.get("hourly") or {}
    times = hourly_raw.get("time") or []
    temps = hourly_raw.get("temperature_2m") or []
    hcodes = hourly_raw.get("weather_code") or []
    clouds = hourly_raw.get("cloud_cover") or []
    precs = hourly_raw.get("precipitation") or []
    pprobs = hourly_raw.get("precipitation_probability") or []
    hwinds = hourly_raw.get("wind_speed_10m") or []
    hdirs = hourly_raw.get("wind_direction_10m") or []
    hpress = hourly_raw.get("surface_pressure") or []

    def _h(seq, index, default=0.0) -> float:
        try:
            return float(seq[index]) if index < len(seq) and seq[index] is not None else default
        except (TypeError, ValueError):
            return default

    # 找到第一个不早于当前整点的时间
    now_hour = time.strftime("%Y-%m-%dT%H:00", time.localtime())
    start = 0
    for index, stamp in enumerate(times):
        if str(stamp) >= now_hour:
            start = index
            break
    for index in range(start, min(start + 24, len(times))):
        stamp = str(times[index])
        hour_label = stamp[11:13] if len(stamp) >= 13 else ""
        hourly.append(
            HourlyForecast(
                hour=hour_label,
                temperature=_h(temps, index),
                code=int(hcodes[index]) if index < len(hcodes) else 0,
                time=stamp,
                pressure=_h(hpress, index),
                cloud_cover=_h(clouds, index),
                precip=_h(precs, index),
                precip_prob=_h(pprobs, index),
                wind_speed=_h(hwinds, index),
                wind_dir=_h(hdirs, index),
            )
        )

    # 3 小时气压趋势：从逐小时 surface_pressure 里取 3 小时前的值做差。
    # 气压变化是钓鱼判断里最有价值的单一信号（锋前缓降往往鱼口最猛）。
    pressure_trend: Optional[float] = None
    pressures = hourly_raw.get("surface_pressure") or []
    if current.pressure > 0 and pressures:
        want = time.strftime("%Y-%m-%dT%H:00", time.localtime(time.time() - 3 * 3600))
        picked = None
        for index, stamp in enumerate(times):
            if str(stamp) <= want and index < len(pressures):
                picked = float(pressures[index])
            elif str(stamp) > want:
                break
        # 找不到 3 小时前的样本（如凌晨时段数组还没覆盖到）就留 None
        if picked is not None:
            pressure_trend = round(current.pressure - picked, 1)

    # 未来 6 小时气压变化：锋前「还在掉」比「已经掉完」更值得下杆，
    # 而「要回升」通常意味着鱼口即将转淡。这是比过去趋势更前瞻的信号。
    pressure_next6: Optional[float] = None
    if current.pressure > 0 and hourly:
        target = time.time() + 6 * 3600
        for item in hourly:
            stamp = item.time
            try:
                moment = time.mktime(time.strptime(stamp, "%Y-%m-%dT%H:%M"))
            except (ValueError, TypeError):
                continue
            if moment >= target and item.pressure > 0:
                pressure_next6 = round(item.pressure - current.pressure, 1)
                break
        if pressure_next6 is None and hourly[-1].pressure > 0:
            pressure_next6 = round(hourly[-1].pressure - current.pressure, 1)

    report = WeatherReport(
        latitude=lat,
        longitude=lon,
        fetched_at=time.time(),
        current=current,
        daily=daily,
        hourly=hourly,
        source="network",
        pressure_trend=pressure_trend,
        pressure_next6=pressure_next6,
    )
    return report


class WeatherService:
    """天气服务的门面：定位 + 取数 + 缓存 + 兜底，串成一个可靠的整体。"""

    def __init__(self, cache_path: str | Path | None = None):
        self.cache_path = Path(cache_path) if cache_path else None
        self._cache: Optional[Dict[str, Any]] = None

    # ---- 缓存 ----

    def _load_cache(self) -> Dict[str, Any]:
        if self._cache is not None:
            return self._cache
        if self.cache_path is None:
            self._cache = {}
            return self._cache
        payload, _reason = read_json_object(self.cache_path)
        self._cache = payload or {}
        return self._cache

    def _save_cache(self, report: WeatherReport, city: str) -> None:
        if self.cache_path is None:
            return
        payload = {
            "city": city,
            "latitude": report.latitude,
            "longitude": report.longitude,
            "fetched_at": report.fetched_at,
            "current": _current_to_dict(report.current),
            "daily": [_daily_to_dict(item) for item in report.daily],
            "hourly": [_hourly_to_dict(item) for item in report.hourly],
            "pressure_trend": report.pressure_trend,
            "pressure_next6": report.pressure_next6,
        }
        atomic_write_json(self.cache_path, payload)
        self._cache = payload

    def load_cached(self) -> Optional[WeatherReport]:
        """读缓存，返回最近一次成功的报告；没有缓存返回 None。"""
        payload = self._load_cache()
        if not payload or "current" not in payload:
            return None
        report = WeatherReport(
            city=str(payload.get("city", "")),
            latitude=float(payload.get("latitude", 0)),
            longitude=float(payload.get("longitude", 0)),
            fetched_at=float(payload.get("fetched_at", 0)),
            current=_current_from_dict(payload.get("current")),
            daily=[_daily_from_dict(item) for item in payload.get("daily", [])],
            hourly=[_hourly_from_dict(item) for item in payload.get("hourly", [])],
            source="cache",
            pressure_trend=(
                float(payload["pressure_trend"])
                if payload.get("pressure_trend") is not None
                else None
            ),
            pressure_next6=(
                float(payload["pressure_next6"])
                if payload.get("pressure_next6") is not None
                else None
            ),
        )
        return report

    # ---- 取数 ----

    @staticmethod
    def _with_fallback_note(
        cached: Optional[WeatherReport], reason: str
    ) -> Optional[WeatherReport]:
        """给缓存报告打上显式兜底说明，禁止静默伪装成查询结果。"""
        if cached is None:
            return None
        cached.source = "cache"
        cached.fallback_note = reason
        return cached

    def fetch_at(self, lat: float, lon: float, city: str) -> WeatherReport:
        """按已知经纬度取数（候选选择 / 精确地址用），不走地理编码。"""
        report = fetch_forecast(lat, lon)
        report.city = city
        self._save_cache(report, city)
        return report

    def fetch(self, city: str, use_cache_fallback: bool = True) -> WeatherReport:
        """按城市名取数；失败时回退缓存并显式说明。

        抛出 ValueError 当且仅当「既取不到网、又没有缓存可兜底」。
        """
        cached = self.load_cached() if use_cache_fallback else None
        try:
            located = geocode(city)
            if located is None:
                note = f"未找到「{city}」，无法显示该地点天气"
                fallback = self._with_fallback_note(cached, note)
                if fallback:
                    fallback.fallback_note = (
                        f"{note}；以下是上次缓存的「{fallback.city}」数据"
                    )
                    return fallback
                raise ValueError(f"{note}，请检查名称或输入经纬度")
            lat, lon, resolved = located
            report = fetch_forecast(lat, lon)
            report.city = resolved
            self._save_cache(report, resolved)
            return report
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            fallback = self._with_fallback_note(cached, "天气数据获取失败")
            if fallback:
                fallback.fallback_note = (
                    f"获取「{city}」天气失败；以下是上次缓存的「{fallback.city}」数据"
                )
                return fallback
            raise ValueError("天气数据获取失败，请检查网络连接")


# ---------------------------------------------------------------------------
# 序列化辅助
# ---------------------------------------------------------------------------


def _current_to_dict(item: Optional[CurrentWeather]) -> Optional[Dict[str, Any]]:
    if item is None:
        return None
    return {
        "temperature": item.temperature,
        "apparent": item.apparent,
        "humidity": item.humidity,
        "wind_speed": item.wind_speed,
        "code": item.code,
        "time": item.time,
        "pressure": item.pressure,
        "cloud_cover": item.cloud_cover,
        "precipitation": item.precipitation,
        "wind_dir": item.wind_dir,
    }


def _current_from_dict(data: Optional[Dict[str, Any]]) -> Optional[CurrentWeather]:
    if not data:
        return None
    return CurrentWeather(
        temperature=float(data.get("temperature", 0)),
        apparent=float(data.get("apparent", 0)),
        humidity=float(data.get("humidity", 0)),
        wind_speed=float(data.get("wind_speed", 0)),
        code=int(data.get("code", 0)),
        time=str(data.get("time", "")),
        pressure=float(data.get("pressure", 0) or 0),
        cloud_cover=float(data.get("cloud_cover", 0) or 0),
        precipitation=float(data.get("precipitation", 0) or 0),
        wind_dir=float(data.get("wind_dir", 0) or 0),
    )


def _daily_to_dict(item: DailyForecast) -> Dict[str, Any]:
    return {
        "date": item.date,
        "code": item.code,
        "temp_max": item.temp_max,
        "temp_min": item.temp_min,
        "precip_prob": item.precip_prob,
        "precip_sum": item.precip_sum,
        "wind_max": item.wind_max,
        "uv_index": item.uv_index,
        "sunrise": item.sunrise,
        "sunset": item.sunset,
    }


def _daily_from_dict(data: Dict[str, Any]) -> DailyForecast:
    # 全部用 .get 默认值：旧缓存文件没有这些字段也能正常读取
    return DailyForecast(
        date=str(data.get("date", "")),
        code=int(data.get("code", 0)),
        temp_max=float(data.get("temp_max", 0)),
        temp_min=float(data.get("temp_min", 0)),
        precip_prob=float(data.get("precip_prob", 0) or 0),
        precip_sum=float(data.get("precip_sum", 0) or 0),
        wind_max=float(data.get("wind_max", 0) or 0),
        uv_index=float(data.get("uv_index", 0) or 0),
        sunrise=str(data.get("sunrise", "") or ""),
        sunset=str(data.get("sunset", "") or ""),
    )


def _hourly_to_dict(item: HourlyForecast) -> Dict[str, Any]:
    return {
        "hour": item.hour,
        "temperature": item.temperature,
        "code": item.code,
        "time": item.time,
        "pressure": item.pressure,
        "cloud_cover": item.cloud_cover,
        "precip": item.precip,
        "precip_prob": item.precip_prob,
        "wind_speed": item.wind_speed,
        "wind_dir": item.wind_dir,
    }


def _hourly_from_dict(data: Dict[str, Any]) -> HourlyForecast:
    return HourlyForecast(
        hour=str(data.get("hour", "")),
        temperature=float(data.get("temperature", 0)),
        code=int(data.get("code", 0)),
        time=str(data.get("time", "") or ""),
        pressure=float(data.get("pressure", 0) or 0),
        cloud_cover=float(data.get("cloud_cover", 0) or 0),
        precip=float(data.get("precip", 0) or 0),
        precip_prob=float(data.get("precip_prob", 0) or 0),
        wind_speed=float(data.get("wind_speed", 0) or 0),
        wind_dir=float(data.get("wind_dir", 0) or 0),
    )
