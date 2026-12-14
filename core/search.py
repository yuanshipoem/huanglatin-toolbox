"""工具搜索：字段加权 + 空格分词 + 拼音首字母。

设计目标：
- 输入「数据」能命中名称、分类、描述、详细介绍任一处；
- 输入「sj」「tj」这类拼音首字母也能命中，方便中文用户双手不离字母区；
- 名称命中权重远高于描述，结果顺序符合直觉；
- 已绑定可用路径的工具排在前面（搜索是为了启动，不是为了看列表）。

拼音首字母不依赖任何第三方库：GB2312 一级汉字（3755 个）本身就是按拼音排序的，
按区位码区间即可反推首字母。
"""

from __future__ import annotations

from typing import Iterable, List, Sequence, Tuple

# GB2312 一级汉字首字母区间（含端点）。表为行业通用分段，覆盖 A–Z（无 I/U/V）。
_INITIAL_SEGMENTS: Tuple[Tuple[str, int, int], ...] = (
    ("A", 0xB0A1, 0xB0C4),
    ("B", 0xB0C5, 0xB2C0),
    ("C", 0xB2C1, 0xB4ED),
    ("D", 0xB4EE, 0xB6E9),
    ("E", 0xB6EA, 0xB7A1),
    ("F", 0xB7A2, 0xB8C0),
    ("G", 0xB8C1, 0xB9FD),
    ("H", 0xB9FE, 0xBBF6),
    ("J", 0xBBF7, 0xBFA5),
    ("K", 0xBFA6, 0xC0AB),
    ("L", 0xC0AC, 0xC2E7),
    ("M", 0xC2E8, 0xC4C2),
    ("N", 0xC4C3, 0xC5B5),
    ("O", 0xC5B6, 0xC5BD),
    ("P", 0xC5BE, 0xC6D9),
    ("Q", 0xC6DA, 0xC8BA),
    ("R", 0xC8BB, 0xC8F5),
    ("S", 0xC8F6, 0xCBF9),
    ("T", 0xCBFA, 0xCDD9),
    ("W", 0xCDDA, 0xCEF3),
    ("X", 0xCEF4, 0xD1B8),
    ("Y", 0xD1B9, 0xD4D0),
    ("Z", 0xD4D1, 0xD7F9),
)


def _char_initial(ch: str) -> str:
    """单个字符的检索键：汉字取拼音首字母，其余字符保留小写原样。"""
    if not ch.strip():
        return ""
    if "\u4e00" <= ch <= "\u9fff":
        try:
            encoded = ch.encode("gb2312")
        except UnicodeEncodeError:  # 生僻字（GB2312 之外）
            return ""
        if len(encoded) != 2:
            return ""
        code = (encoded[0] << 8) | encoded[1]
        for letter, low, high in _INITIAL_SEGMENTS:
            if low <= code <= high:
                return letter.lower()
        return ""
    return ch.lower()


def pinyin_initials(text: str) -> str:
    """整串文本的拼音首字母（英文与数字原样保留，符号丢弃）。"""
    if not text:
        return ""
    return "".join(_char_initial(ch) for ch in text)


def _field_score(term: str, text: str, weight: int) -> int:
    """单字段匹配得分：前缀 > 词首 > 任意位置。"""
    if not text:
        return 0
    lowered = text.lower()
    if lowered.startswith(term):
        return weight * 3
    index = lowered.find(term)
    if index < 0:
        return 0
    # 命中在词首（空格 / 连字符 / 中点之后）比在词中更有意义
    if index > 0 and lowered[index - 1] in " -_·/":
        return weight * 2
    return weight


def split_terms(keyword: str) -> List[str]:
    """空格分词，全部转小写；空串返回空列表。"""
    return [term for term in keyword.lower().split() if term]


def score_tool(terms: Sequence[str], tool, category) -> int:
    """多关键词 AND 评分（每个词都得命中至少一个字段，否则返回 0）。"""
    name = getattr(tool, "name", "") or ""
    description = getattr(tool, "description", "") or ""
    detail = getattr(tool, "detail", "") or ""
    version = getattr(tool, "version", "") or ""
    category_name = getattr(category, "name", "") or ""

    name_initials = pinyin_initials(name)
    category_initials = pinyin_initials(category_name)

    total = 0
    for term in terms:
        best = max(
            _field_score(term, name, 100),
            _field_score(term, version, 60),
            _field_score(term, detail, 40),
            _field_score(term, description, 35),
            _field_score(term, category_name, 25),
            # 首字母：名称权重高，分类权重低
            _field_score(term, name_initials, 90),
            _field_score(term, category_initials, 20),
        )
        if best <= 0:
            return 0
        total += best

    # 可直接启动的工具优先（搜索多半是为了马上用）
    if getattr(tool, "is_ready", False):
        total += 15
    return total


def ranked_search(entries: Iterable[Tuple[object, object]], keyword: str) -> List[Tuple[object, object]]:
    """对 (category, tool) 序列做加权排序搜索。"""
    terms = split_terms(keyword)
    if not terms:
        return []
    scored = []
    for order, (category, tool) in enumerate(entries):
        score = score_tool(terms, tool, category)
        if score > 0:
            scored.append((score, order, category, tool))
    # 分数降序；同分保持原有目录顺序，结果稳定不跳动
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [(category, tool) for _score, _order, category, tool in scored]
