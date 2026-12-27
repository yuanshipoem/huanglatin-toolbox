"""徽章文字也是收藏的一部分：每枚都要完整、独特，适合在画馆里慢慢读。"""

from __future__ import annotations

from collections import Counter

from core.sprite_medals import MEDALS, MEDAL_BOOKS


def test_all_thirty_six_medals_have_complete_unique_copy() -> None:
    assert len(MEDAL_BOOKS) == 6
    assert len(MEDALS) == 36
    assert [medal["book"] for medal in MEDALS] == [
        book["id"] for book in MEDAL_BOOKS for _ in range(6)
    ]

    for field in ("id", "title", "glyph", "desc", "hint", "memory", "sprite"):
        values = [medal[field] for medal in MEDALS]
        assert all(isinstance(value, str) and value.strip() == value and value for value in values)
        assert all(count == 1 for count in Counter(values).values()), field


def test_medal_copy_stays_within_the_gallery_and_bubble_budgets() -> None:
    # 标题在 150px 宽的名牌上单行显示，小精灵原话还要放进报喜气泡。
    # 限定得稍宽松，既挡住误写成长段落，也给以后润色留出余地。
    limits = {"title": 10, "desc": 40, "hint": 48, "memory": 48, "sprite": 36}
    for medal in MEDALS:
        for field, limit in limits.items():
            value = medal[field]
            assert len(value) <= limit, (medal["id"], field, len(value))

        ending = medal["title"].endswith(("。", "！", "？", "……"))
        assert not ending, medal["id"]
        for field in ("desc", "memory", "sprite"):
            assert medal[field].endswith(("。", "！", "？", "……")), (medal["id"], field)
        assert "  " not in medal["sprite"], medal["id"]
        assert not medal["sprite"].startswith("  "), medal["id"]
