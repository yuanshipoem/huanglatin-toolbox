"""统计报表的紧凑空态、分段恢复与滚动条外观回归测试。"""

from __future__ import annotations

from pathlib import Path

from core.agents.activity import AgentActivityReport
from core.models import Catalog
from ui.activity_page import ActivityPage
from ui.theme import Theme, stylesheet


ROOT = Path(__file__).resolve().parents[1]


class _StubAgentLog:
    def __init__(self, report: AgentActivityReport):
        self.value = report

    def report(self, _period: str = "week") -> AgentActivityReport:
        return self.value


def _empty_word_report() -> dict:
    return {
        "period_words": 0,
        "period_minutes": 0.0,
        "today_words": 0,
        "documents": 0,
        "daily": [("2026-12-01", 0), ("2026-12-02", 0)],
        "top": [],
        "stage": {"stage_name": "数码蛋"},
    }


def _page(qapp, tmp_path: Path, word: dict | None = None) -> ActivityPage:
    catalog = Catalog(
        ROOT / "data" / "tools.json",
        tmp_path / "user_tools.json",
        tmp_path / "state.json",
    )
    page = ActivityPage(catalog)
    page._writing_report = lambda: word if word is not None else _empty_word_report()
    page.refresh()
    return page


def test_empty_word_and_agent_reports_keep_only_headers_and_guidance(qapp, tmp_path: Path) -> None:
    page = _page(qapp, tmp_path)
    try:
        # Word：只留下卡头与一行引导，不再铺开三块零值指标和空柱状图。
        assert not page.word_empty_hint.isHidden()
        assert page.word_metrics.isHidden()
        assert page.word_bars_label.isHidden()
        assert page.word_bars.isHidden()
        assert page.word_top_label.isHidden()
        assert page.word_docs_empty.isHidden()
        assert all(row.isHidden() for row in page.word_rows)
        assert "导入 .docx" in page.word_empty_hint.accessibleName()

        # Agent：没有记录时与 Word 空态一致，连 meta 都提示正在等待数据。
        assert not page.agent_empty_hint.isHidden()
        assert page.agent_metrics.isHidden()
        assert page.agent_bars.isHidden()
        assert page.agent_providers.isHidden()
        assert page.agent_recent_host.isHidden()
        assert page.agent_empty.isHidden()
        assert page.agent_meta.text() == "等待会话数据"
        assert "开启会话监视" in page.agent_empty_hint.accessibleName()
    finally:
        page.close()


def test_reports_restore_full_charts_and_use_agent_specific_empty_copy(qapp, tmp_path: Path) -> None:
    word = {
        **_empty_word_report(),
        "period_words": 26,
        "period_minutes": 12.0,
        "today_words": 8,
        "documents": 1,
        "daily": [("2026-12-01", 4), ("2026-12-02", 22)],
        "top": [("草稿.docx", 120, 26)],
        "stage": {"stage_name": "幼年期"},
    }
    page = _page(qapp, tmp_path, word)
    try:
        assert page.word_empty_hint.isHidden()
        assert not page.word_metrics.isHidden()
        assert not page.word_bars_label.isHidden()
        assert not page.word_bars.isHidden()
        assert page.word_metrics.values == ("+26", "12 分钟", "1")
        assert not page.word_top_label.isHidden()
        assert page.word_docs_empty.isHidden()  # 已有文档时不显示“没有文档”占位
        assert page.word_rows[0].name == "草稿.docx"
        assert not page.word_rows[0].isHidden()
        assert all(row.isHidden() for row in page.word_rows[1:])

        # 会话存在但还没有忙碌区段：保留指标与来源，图表用 Agent 自己的文案。
        page.agent_log = _StubAgentLog(
            AgentActivityReport(
                sessions=3,
                completed=0,
                busy_seconds=0.0,
                daily=[("2026-12-01", 0.0), ("2026-12-02", 0.0)],
                providers=[("harness", 3)],
                recent=[],
            )
        )
        page.refresh()
        assert page.agent_empty_hint.isHidden()
        assert not page.agent_metrics.isHidden()
        assert not page.agent_bars.isHidden()
        assert not page.agent_providers.isHidden()
        assert not page.agent_recent_host.isHidden()
        assert not page.agent_empty.isHidden()
        assert page.agent_meta.text() == "会话快照自动汇总"
        assert page.agent_bars.empty_title == "近段时间还没有忙碌记录"
        assert "会话出现可计时的忙碌时段" in page.agent_bars.empty_hint
        assert "双击" not in page.agent_bars.empty_hint

        # 加入真正的忙碌记录和最近动态后，列表出现，空提示收起。
        page.agent_log.value = AgentActivityReport(
            sessions=3,
            completed=2,
            busy_seconds=90.0,
            daily=[("2026-12-02", 90.0)],
            providers=[("harness", 3)],
            recent=[(1_767_224_400.0, "整理周报", "done")],
        )
        page.refresh()
        assert not page.agent_bars.isHidden()
        assert len(page.agent_recent_rows) == 1
        assert page.agent_empty.isHidden()

        # 回到完全没有活动时，上一轮动态行必须清掉，且回到紧凑空态。
        page.agent_log.value = AgentActivityReport()
        page.refresh()
        assert not page.agent_empty_hint.isHidden()
        assert page.agent_metrics.isHidden()
        assert page.agent_providers.isHidden()
        assert page.agent_recent_rows == []
    finally:
        page.close()


def test_scrollbars_explicitly_paint_transparent_tracks(qapp) -> None:
    original = (Theme.light_theme, Theme.dark_theme, Theme.theme_mode, bool(Theme.dark))
    try:
        for dark, expected in ((False, "light"), (True, "dark")):
            Theme.set_pair("light", "dark", dark=dark, theme_mode=expected)
            p = Theme.palette()
            qss = stylesheet()
            assert "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }" in qss
            assert "QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }" in qss
            assert "QScrollBar::handle:vertical:hover, QScrollBar::handle:vertical:pressed" in qss
            # 滚动条不只是“可见”：轨道铺满宽度，滑块加宽并保留圆头与足够长度。
            assert f"QScrollBar:vertical {{\n        background: {p.scroll_track};" in qss
            assert f"QScrollBar::handle:vertical {{\n        background: {p.scroll_handle}; border: none; border-radius: 7px; min-height: 36px;" in qss
            assert "QScrollBar:vertical" in qss and "width: 14px;" in qss
            assert f"QScrollBar::handle:vertical:hover, QScrollBar::handle:vertical:pressed {{ background: {p.text_secondary}; }}" in qss
    finally:
        Theme.light_theme, Theme.dark_theme, Theme.theme_mode, Theme.dark = original
