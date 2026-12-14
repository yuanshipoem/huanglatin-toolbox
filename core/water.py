"""水体与鱼种库：把「你在哪片水边」翻译成「那里有什么鱼、今天该钓谁」。

## 为什么这一层必须本地化

实测过：GBIF 在京郊 200 公里内的鱼类记录数是 **0**——国内内陆水域的公开物种
点位数据基本是空白。OSM 的中文水体命名也不全。所以「某条河有什么鱼」这件事
只能靠本地整理，不能靠接口。

好处是它更可控：几十种鱼、每种一行属性，几十 KB，零请求、零依赖、离线可用。

## 数据口径（重要）

- 鱼种属性（活跃温区、水层、昼伏夜出等）来自钓鱼常识与文献区间，是**经验近似**，
  不是实测生理参数。面板上用「适配度」而不是「出现概率」，就是为了不overclaim。
- 水体鱼种池按流域给基线，个别水体再用 `extra` 覆盖。比如永定河因为南水北调
  生态补水后常年有水，鱤、鳜已经是稳定种群——这类「人为改变导致的新增种」
  必须单独标注，否则按流域基线推会漏掉。
- 长江干流十年禁渔：只作物种参考，明确标注不建议垂钓。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple


@dataclass(frozen=True)
class Species:
    key: str
    name: str
    category: str              # 杂食 / 植食 / 滤食 / 掠食
    methods: Tuple[str, ...]   # ("rod",) / ("lure",) / 两者
    temp: Tuple[float, float, float, float]  # 下限 / 舒适下限 / 舒适上限 / 上限 ℃
    layer: str                 # 上层 / 中上 / 中 / 中下 / 底
    dawn_dusk: bool = False    # 晨昏窗口型
    nocturnal: bool = False    # 夜行
    overcast: bool = False     # 喜阴（阴天更好）
    turbid: bool = False       # 喜浑水
    hardy: bool = False        # 耐低氧（闷热天仍有口）
    nuisance: bool = False     # 小杂鱼：闹钩为主，不建议当目标鱼
    trophy: bool = False       # 路亚「正经目标鱼」：大个体掠食鱼，值得专门去打
    tip_rod: str = ""
    tip_lure: str = ""
    note: str = ""

    def tip(self, mode: str) -> str:
        return self.tip_lure if mode == "lure" else self.tip_rod


def _s(key, name, cat, methods, temp, layer, **kw) -> Species:
    return Species(key=key, name=name, category=cat, methods=methods, temp=temp, layer=layer, **kw)


# ---------------------------------------------------------------------------
# 鱼种表
# ---------------------------------------------------------------------------

SPECIES_LIST: List[Species] = [
    # ---- 手竿主力 ----
    _s("ji", "鲫鱼", "杂食", ("rod",), (3, 12, 25, 33), "底", hardy=True,
       tip_rod="小钩细线、蚯蚓或红虫，钓底守口", note="全年可钓，冷天最后的体面"),
    _s("li", "鲤鱼", "杂食", ("rod",), (5, 18, 28, 33), "底",
       tip_rod="玉米或颗粒，安静守底，别频繁提竿", note="警惕性高，越安静越好"),
    _s("cao", "草鱼", "植食", ("rod",), (12, 20, 30, 34), "中下",
       tip_rod="鲜嫩玉米、嫩草，钓半水", note="天热才活跃"),
    _s("qing", "青鱼", "杂食", ("rod",), (15, 22, 28, 32), "底",
       tip_rod="螺蛳、大颗粒，重窝守钓", note="大水面才有，个体偏大"),
    _s("lian", "鲢鱼", "滤食", ("rod",), (15, 22, 30, 34), "中上",
       tip_rod="钓浮，雾化好的酸臭饵", note="靠雾化诱，不靠味型"),
    _s("yong", "鳙鱼", "滤食", ("rod",), (15, 22, 30, 34), "中上",
       tip_rod="钓浮，酸臭雾化饵，钓层略低于鲢", note="大水面滤食主力"),
    _s("bian", "鳊鱼", "植食", ("rod",), (12, 18, 26, 31), "中下",
       tip_rod="麦粒、嫩玉米，钓离底", note="成群，来一串"),
    _s("baitiao", "白条", "杂食", ("rod", "lure"), (8, 18, 28, 33), "上层", hardy=True, nuisance=True,
       tip_rod="小钩快抽、腥饵，或干脆换大饵避它", tip_lure="微物亮片 1–3g，快收",
       note="闹钩主力，有它说明水里有鱼"),
    _s("maisui", "麦穗", "杂食", ("rod",), (5, 16, 27, 31), "底", nuisance=True,
       tip_rod="细钩小饵，钓底；多了就换钓点", note="小杂鱼，多数时候是麻烦"),
    _s("makou", "马口", "掠食", ("rod", "lure"), (8, 14, 22, 27), "中上",
       tip_rod="细线小钩、虫饵顺流放", tip_lure="微物亮片 2–5g，上游抛向下游收",
       note="溪流健将，水质好的标志"),
    _s("kuanqi", "宽鳍鱲", "杂食", ("rod", "lure"), (8, 14, 22, 27), "中上",
       tip_rod="小钩细线，虫饵", tip_lure="微物亮片，浅滩快收", note="溪流鱼，颜色好看"),
    _s("huangsang", "黄颡", "掠食", ("rod",), (8, 18, 26, 31), "底", nocturnal=True, turbid=True,
       tip_rod="夜钓，蚯蚓或鸡肝，钓底", note="夜里才放开，浑水更好"),
    _s("nian", "鲶鱼", "掠食", ("rod", "lure"), (15, 22, 30, 34), "底", nocturnal=True, turbid=True,
       tip_rod="夜钓，鸡肝或大蚯蚓，钓底", tip_lure="软虫贴底慢拖，找深坑",
       note="雨后浑水最活跃"),
    _s("niqiu", "泥鳅", "杂食", ("rod",), (8, 18, 28, 32), "底", hardy=True,
       tip_rod="细钩，蚯蚓，贴底", note="缺氧水也能活"),
    _s("luofei", "罗非", "杂食", ("rod", "lure"), (18, 24, 30, 35), "中下", hardy=True,
       tip_rod="腥饵、小钩，钓离底", tip_lure="小软虫、小亮片，慢收",
       note="南方主力，怕冷"),
    _s("ling", "鲮鱼", "植食", ("rod",), (18, 22, 30, 34), "底",
       tip_rod="花生麸、藻饵，钓底", note="南方水域"),
    _s("chiyan", "赤眼鳟", "杂食", ("rod", "lure"), (12, 18, 27, 31), "中",
       tip_rod="玉米、面饵，钓中下层", tip_lure="小亮片、小米诺", note="流水口常见"),
    _s("gu", "鲴鱼", "植食", ("rod",), (12, 18, 27, 31), "底",
       tip_rod="藻腥饵，钓底，口很轻", note="刮食藻类，漂相细微"),
    _s("pangpi", "鳑鲏", "杂食", ("rod",), (8, 16, 27, 31), "中", nuisance=True,
       tip_rod="极小钩，面饵", note="小杂鱼，多说明水质尚可"),
    _s("huyu", "虾虎", "掠食", ("rod",), (8, 16, 27, 31), "底", nuisance=True,
       tip_rod="小钩挂蚯蚓，贴底", note="底层小猎手"),
    _s("huangshan", "黄鳝", "掠食", ("rod",), (15, 22, 30, 34), "底", nocturnal=True,
       tip_rod="夜钓，蚯蚓穿钩，找石缝草洞", note="洞钓，不是常规钓法"),
    _s("daoci", "倒刺鲃", "杂食", ("rod",), (15, 20, 28, 32), "底",
       tip_rod="玉米、面饵，钓急流回水湾", note="南方山溪"),
    # ---- 路亚目标鱼 ----
    _s("gan", "鱤鱼", "掠食", ("lure",), (15, 20, 30, 34), "中上", overcast=True, trophy=True,
       tip_lure="米诺或铅笔，中上层快收，注意追饵的水花",
       note="掠食性强、长得快；永定河为生态补水后新增种群"),
    _s("gui", "鳜鱼", "掠食", ("lure",), (12, 18, 28, 32), "底", trophy=True,
       tip_lure="软虫配铅头钩，贴底慢拖，专找结构（石堆、桥墩、坎）",
       note="伏击型，不追快饵；永定河为补水后新增"),
    _s("qiaozui", "翘嘴", "掠食", ("lure",), (12, 20, 28, 33), "中上", dawn_dusk=True, trophy=True,
       tip_lure="亮片或米诺，晨昏远投，贴水面收", note="窗口很短，错过就没了"),
    _s("heiyu", "黑鱼", "掠食", ("lure",), (15, 22, 30, 34), "上", turbid=True, hardy=True, trophy=True,
       tip_lure="雷蛙，草洞和浮萍边，停顿后再抽", note="耐低氧，闷热天反而活跃"),
    _s("luyu", "大口黑鲈", "掠食", ("lure",), (15, 20, 28, 32), "中下", trophy=True,
       tip_lure="软虫、胡须佬，找结构边缘", note="水库与野塘"),
    _s("gouyu", "狗鱼", "掠食", ("lure",), (4, 10, 18, 23), "中", trophy=True,
       tip_lure="大号亮片、软鱼，冷水快收", note="北方冷水水域"),
    _s("hongzun", "虹鳟", "掠食", ("lure",), (4, 10, 16, 21), "中上", trophy=True,
       tip_lure="小亮片、小勺，冷水溪流上游抛", note="冷水性，水温过 20℃ 基本停口"),
]

SPECIES: Dict[str, Species] = {s.key: s for s in SPECIES_LIST}


# ---------------------------------------------------------------------------
# 流域基线鱼种池
# ---------------------------------------------------------------------------

BASIN_POOLS: Dict[str, List[str]] = {
    "海河": ["ji", "li", "cao", "lian", "yong", "bian", "baitiao", "maisui",
             "makou", "kuanqi", "huangsang", "nian", "niqiu"],
    "黄河": ["ji", "li", "cao", "qing", "lian", "yong", "nian", "huangsang",
             "baitiao", "maisui", "chiyan"],
    "长江": ["ji", "li", "cao", "qing", "lian", "yong", "bian", "baitiao",
             "maisui", "qiaozui", "gui", "nian", "huangsang", "gu", "chiyan"],
    "珠江": ["ji", "li", "cao", "lian", "yong", "luofei", "ling", "nian",
             "huangsang", "baitiao", "qiaozui", "gui"],
    "黑龙江": ["ji", "li", "cao", "nian", "huangsang", "makou", "gouyu",
               "baitiao", "maisui"],
    "辽河": ["ji", "li", "cao", "lian", "nian", "huangsang", "baitiao", "maisui"],
    "东南沿海": ["ji", "li", "cao", "luofei", "ling", "luyu", "qiaozui", "gui"],
}

BASIN_DEFAULT = ["ji", "li", "cao", "baitiao", "maisui", "huangsang", "nian"]


# ---------------------------------------------------------------------------
# 水体表
# ---------------------------------------------------------------------------


@dataclass
class WaterBody:
    name: str
    basin: str
    kind: str                      # 河流 / 水库 / 湖泊 / 运河 / 溪流
    lat: float
    lon: float
    aliases: Tuple[str, ...] = ()
    extra: Tuple[str, ...] = ()    # 覆盖/新增鱼种
    excluded: Tuple[str, ...] = () # 本地没有的流域基线鱼种，剔掉
    note: str = ""
    closed: str = ""               # 禁渔/限制提示

    @property
    def label(self) -> str:
        return f"{self.name} · {self.kind} · {self.basin}流域"


WATER_BODIES: List[WaterBody] = [
    # ---- 海河流域（华北）----
    WaterBody("永定河", "海河", "河流", 39.90, 116.30, aliases=("永定新河", "官厅山峡"),
              extra=("gan", "gui"),
              note="南水北调生态补水后常年有水，鱤、鳜已是稳定种群"),
    WaterBody("潮白河", "海河", "河流", 40.05, 116.75, aliases=("潮白新河",),
              note="北京东侧主要行洪河道，橡胶坝段水面稳定"),
    WaterBody("北运河", "海河", "运河", 39.75, 117.05, aliases=("京杭大运河北京段",),
              note="景观河道，水质随补水波动"),
    WaterBody("温榆河", "海河", "河流", 40.05, 116.45, note="常年有水，野钓点较多"),
    WaterBody("凉水河", "海河", "河流", 39.80, 116.40, note="城区河道，鱼小密度高"),
    WaterBody("密云水库", "海河", "水库", 40.49, 116.94,
              extra=("qiaozui", "gui", "luyu"), note="大水面深水，翘嘴与鳜都有；保护区限制多",
              closed="饮用水源保护区，多数岸段禁钓"),
    WaterBody("官厅水库", "海河", "水库", 40.35, 115.78, extra=("qiaozui", "gan"),
              note="永定河上游大水面"),
    WaterBody("十三陵水库", "海河", "水库", 40.26, 116.25, note="小水面，鱼密度靠放流"),
    WaterBody("怀柔水库", "海河", "水库", 40.32, 116.62, note="小水面"),
    WaterBody("白洋淀", "海河", "湖泊", 38.93, 115.99, aliases=("白洋淀湿地",),
              extra=("heiyu", "qiaozui"), note="芦苇荡水乡，黑鱼与翘嘴是本地路亚主力"),
    # ---- 黄河流域 ----
    WaterBody("黄河", "黄河", "河流", 34.90, 112.30, aliases=("黄河干流", "小浪底"),
              extra=("nian",), note="含沙量高，水色浑黄，路亚效果差"),
    WaterBody("汾河", "黄河", "河流", 37.80, 112.55, note="山西境内"),
    WaterBody("渭河", "黄河", "河流", 34.45, 108.90, note="陕西境内"),
    # ---- 长江流域 ----
    WaterBody("长江", "长江", "河流", 30.50, 114.30, aliases=("长江干流",),
              extra=("qiaozui", "gui"),
              note="物种最丰富", closed="长江干流十年禁渔，仅作物种参考，不建议垂钓"),
    WaterBody("汉江", "长江", "河流", 30.60, 114.20, aliases=("汉水",), extra=("qiaozui", "gui")),
    WaterBody("洞庭湖", "长江", "湖泊", 29.30, 112.90, extra=("qiaozui", "gui"),
              note="通江大湖，水位随长江涨落"),
    WaterBody("鄱阳湖", "长江", "湖泊", 29.00, 116.30, extra=("qiaozui", "gui"),
              note="季节性水位变化极大"),
    WaterBody("太湖", "长江", "湖泊", 31.20, 120.20, extra=("qiaozui", "heiyu"),
              note="浅水平底，风浪起得快"),
    WaterBody("洪泽湖", "长江", "湖泊", 33.30, 118.60, extra=("qiaozui",)),
    WaterBody("巢湖", "长江", "湖泊", 31.60, 117.40),
    WaterBody("丹江口水库", "长江", "水库", 32.60, 111.50, extra=("qiaozui", "gui", "gan"),
              note="深水大库，南水北调中线水源"),
    WaterBody("千岛湖", "长江", "水库", 29.60, 119.00, aliases=("新安江水库",),
              extra=("qiaozui", "gui"), note="深水清澈，路亚条件好"),
    # ---- 珠江流域 ----
    WaterBody("珠江", "珠江", "河流", 23.10, 113.30, aliases=("珠江干流",),
              extra=("luofei", "ling")),
    WaterBody("西江", "珠江", "河流", 23.40, 111.50, extra=("luofei", "ling", "qiaozui")),
    # ---- 黑龙江 / 辽河 ----
    WaterBody("黑龙江", "黑龙江", "河流", 48.00, 129.00, aliases=("黑龙江干流",),
              extra=("gouyu",), note="北方冷水河流"),
    WaterBody("松花江", "黑龙江", "河流", 45.80, 126.60, extra=("gouyu",)),
    WaterBody("辽河", "辽河", "河流", 41.50, 122.00),
]

# 流域粗判用的矩形框（纬度下限, 纬度上限, 经度下限, 经度上限），按优先顺序匹配
_BASIN_BOXES: Sequence[Tuple[str, float, float, float, float]] = (
    ("黑龙江", 43.0, 54.0, 119.0, 135.5),
    ("辽河", 40.5, 45.5, 119.0, 125.5),
    ("海河", 38.0, 41.5, 112.5, 118.5),
    ("黄河", 33.0, 41.5, 96.0, 119.5),
    ("珠江", 20.5, 27.0, 102.0, 116.0),
    ("长江", 24.0, 36.0, 96.5, 122.5),
    ("东南沿海", 22.0, 31.5, 116.0, 122.5),
)


def _km_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    dlat = (lat1 - lat2) * 111.0
    dlon = (lon1 - lon2) * 111.0 * math.cos(math.radians((lat1 + lat2) / 2.0))
    return math.hypot(dlat, dlon)


def all_water_names() -> List[str]:
    """补全候选：水体名 + 别名，去重保序。"""
    names: List[str] = []
    for body in WATER_BODIES:
        names.append(body.name)
        names.extend(body.aliases)
    seen = set()
    return [n for n in names if not (n in seen or seen.add(n))]


def match_water(text: str) -> Optional[WaterBody]:
    """按名称/别名匹配水体，先精确再包含。"""
    raw = (text or "").strip()
    if not raw:
        return None
    for body in WATER_BODIES:
        if raw == body.name or raw in body.aliases:
            return body
    # 包含匹配：用户可能输入「永定河房山段」这类
    best: Optional[WaterBody] = None
    best_len = 0
    for body in WATER_BODIES:
        for cand in (body.name, *body.aliases):
            if cand and cand in raw and len(cand) > best_len:
                best, best_len = body, len(cand)
    return best


def nearest_water(lat: float, lon: float, max_km: float = 40.0) -> Optional[WaterBody]:
    best: Optional[WaterBody] = None
    best_d = max_km
    for body in WATER_BODIES:
        d = _km_between(lat, lon, body.lat, body.lon)
        if d < best_d:
            best, best_d = body, d
    return best


def guess_basin(lat: float, lon: float) -> str:
    for name, la0, la1, lo0, lo1 in _BASIN_BOXES:
        if la0 <= lat <= la1 and lo0 <= lon <= lo1:
            return name
    return ""


def pool_for(water: Optional[WaterBody], lat: float, lon: float) -> Tuple[List[Species], str, str]:
    """返回 (鱼种池, 水体描述, 禁渔提示)。

    优先级：指定水体 → 坐标最近的同名水体 → 按坐标粗判流域 → 通用池。
    """
    body = water
    if body is None and lat and lon:
        body = nearest_water(lat, lon)

    if body is not None:
        keys = list(BASIN_POOLS.get(body.basin, BASIN_DEFAULT))
        keys = [k for k in keys if k not in body.excluded]
        for extra in body.extra:
            if extra not in keys:
                keys.append(extra)
        pool = [SPECIES[k] for k in keys if k in SPECIES]
        desc = body.label
        if body.note:
            desc = f"{desc} · {body.note}"
        return pool, desc, body.closed

    basin = guess_basin(lat, lon)
    keys = BASIN_POOLS.get(basin, BASIN_DEFAULT)
    pool = [SPECIES[k] for k in keys if k in SPECIES]
    desc = f"{basin}流域（按坐标推断）" if basin else "未指定水体 · 通用鱼种池"
    return pool, desc, ""


def pool_by_mode(pool: List[Species], mode: str) -> List[Species]:
    return [s for s in pool if mode in s.methods]
