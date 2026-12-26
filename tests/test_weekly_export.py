from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtWidgets import QDialog

from core.weekly import public_headline
from ui.weekly_export import (
    EXPORT_FORMATS,
    WeeklyExportDialog,
    _fit_metric_value,
    build_printable_html,
    render_weekly_image,
)
from ui.weekly_page import WeeklyPage


def sample_report() -> dict:
    weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    return {
        "id": "2026-W52",
        "year": 2026,
        "week": 52,
        "start_date": "2026-12-21",
        "end_date": "2026-12-27",
        "updated_at": datetime(2026, 12, 28, 8, 5).isoformat(),
        "coverage_note": "覆盖：12 月 21 日至 27 日，仅工具箱内可确认的活动。",
        "coverage_partial": False,
        "from_previous_message": "上周想读完《方法》 <草稿>",
        "headline": "这周常用 WPS 与 小精灵，留下 4 天记录。这是带工具名版本。",
        "tools": {
            "launches": 1210,
            "tools_used": 3,
            "seconds": 14700.0,
            "top": [
                {"name": "WPS <文字> & 表格", "category": "办公文档", "launches": 999, "seconds": 10000.0},
                {"name": "小精灵", "category": "辅助工具", "launches": 20, "seconds": 200.0},
            ],
        },
        "writing": {"words": 8320, "seconds": 1500.0, "active_days": 3},
        "agent": {
            "sessions": 3,
            "completed": 7,
            "busy_seconds": 2400.0,
            "providers": [("codex", 2), ("workbuddy", 1)],
        },
        "rhythm": [
            {"date": f"2026-12-{21 + index:02d}", "weekday": day, "active": index < 4}
            for index, day in enumerate(weekdays)
        ],
        "comparisons": [
            {"label": "Word 写作", "summary": "新增 8,320 字，比上周多 1,000 字。"},
        ],
    }


def test_printable_html_escapes_text_and_respects_export_switches():
    report = sample_report()
    response = {"status": "some", "text": "做了些 <b>实际</b> 的事"}
    next_note = "下周先 <i>收尾</i> & 休息"
    document = build_printable_html(
        report,
        response=response,
        next_message=next_note,
        app_name='黄拉丁 <工具箱> & "回顾"',
        include_messages=True,
        include_tool_names=True,
    )
    assert document.startswith("<!doctype html>")
    assert 'lang="zh-CN"' in document
    assert "第 52 周回顾" in document
    assert "12 月 21 日—12 月 27 日" in document
    assert "2026 年第 52 周回顾" in document
    assert "做了些" in document and "我的回应" in document
    assert "下周先 &lt;i&gt;收尾&lt;/i&gt; &amp; 休息" in document
    assert "上周想读完《方法》 &lt;草稿&gt;" in document
    assert "WPS &lt;文字&gt; &amp; 表格" in document
    assert "黄拉丁 &lt;工具箱&gt; &amp; &quot;回顾&quot;" in document
    assert "做了些 &lt;b&gt;实际&lt;/b&gt; 的事" in document
    assert document.count("&lt;script&gt;") == 0
    assert "<script>" not in document and "onclick=\"window.print()\"" in document
    assert '@page { size:A4;' in document
    assert "WPS &lt;文字&gt; &amp; 表格 999 次" in document
    # 隐藏具体名称与来源时，改写公开头条而不只是从列表里删名字。
    private = build_printable_html(
        report,
        response=response,
        next_message=next_note,
        include_messages=False,
        include_tool_names=False,
    )
    assert public_headline(report, include_tool_names=False) in private
    assert "已按导出设置隐藏具体工具名称" in private
    assert "已按导出设置隐藏具体来源名称" in private
    for secret in (
        "WPS &lt;文字&gt; &amp; 表格",
        "小精灵",
        "codex",
        "workbuddy",
        "上周想读完",
        "做了些",
        "下周先",
    ):
        assert secret not in private
    assert "8,320" in private and "3 天有写作" in private


def test_printable_html_coverage_note_and_no_messages(qapp):
    report = sample_report()
    report["coverage_partial"] = True
    report["comparisons"] = []
    document = build_printable_html(report, include_messages=True)
    assert "覆盖提示" in document
    assert document.count("覆盖：12 月 21 日至 27 日") == 1
    assert "更新于 2026-12-28 08:05。" in document
    assert "暂无可靠对比" in document
    assert "给下周留一句话" not in document
    assert "这一周，我的回应" not in document


def test_printable_html_keeps_large_metric_units_and_user_line_breaks(qapp):
    report = sample_report()
    report["tools"]["launches"] = 987_654_321
    report["writing"]["words"] = 987_654_321
    report["agent"]["completed"] = 987_654_321
    document = build_printable_html(
        report,
        response={"status": "some", "text": "第一行回应\n第二行回应"},
        next_message="第一行留言\n第二行留言",
    )
    assert document.count('class="metric-value long"') == 3
    assert '<strong>987,654,321</strong><span>次启动</span>' in document
    assert '<strong>987,654,321</strong><span>字</span>' in document
    assert '<strong>987,654,321</strong><span>项任务</span>' in document
    # 窄屏时数字可缩排，单位作为整体保留；用户输入的两个换行都要保留。
    assert "flex-wrap:wrap" in document and "white-space:nowrap" in document
    assert ".metric-value.long strong { font-size:24px; }" in document
    assert "overflow-wrap:anywhere" in document
    assert '<p class="response-text">第一行回应\n第二行回应</p>' in document
    assert '<p class="next-note">第一行留言\n第二行留言</p>' in document


def test_png_metric_layout_never_drops_unit_or_overflows_narrow_card(qapp):
    for width in (125.0, 169.3, 220.0, 274.7):
        value_font, number_width, stacked, unit_width = _fit_metric_value("987,654,321", "项任务", width)
        assert value_font.pixelSize() >= 18
        assert number_width <= width
        assert unit_width >= 60.0
        if stacked:
            continue
        assert number_width + 10.0 + unit_width <= width

    narrow = render_weekly_image(sample_report(), width=760)
    assert not narrow.isNull() and narrow.width() == 760 and narrow.height() > 1000


def test_render_weekly_image_extends_for_messages_and_contains_paper_palette(qapp, tmp_path):
    report = sample_report()
    full = render_weekly_image(
        report,
        response={"status": "continuing", "text": "还在做，先把这一节写完。"},
        next_message="下周想先把参考文献收齐。",
        width=1080,
    )
    assert not full.isNull()
    assert (full.width(), full.height()) == (1080, full.height())
    assert 1200 < full.height() < 9000
    assert full.pixelColor(0, 0).name() == "#fbf6ea"
    # 页面确实画出了卡片和强调色，而不是一块底色。
    sampled = {
        full.pixelColor(x, y).name()
        for y in range(20, full.height() - 20, 7)
        for x in range(20, full.width() - 20, 7)
    }
    assert "#fffdf6" in sampled
    assert any(color in sampled for color in ("#d98a1f", "#9a5d10"))

    without_messages = render_weekly_image(report, include_messages=False, width=1080)
    assert not without_messages.isNull()
    assert without_messages.height() < full.height()
    assert without_messages.pixelColor(0, 0).name() == "#fbf6ea"
    hidden = render_weekly_image(report, include_tool_names=False, include_messages=False, width=1080)
    assert not hidden.isNull() and hidden.width() == 1080

    output = tmp_path / "周报.png"
    assert full.save(str(output), "PNG") is True
    assert output.stat().st_size > 20_000


def test_weekly_page_exports_three_formats_and_honours_content_choices(qapp, tmp_path):
    report = sample_report()
    from core.weekly import WeeklyReportStore

    store = WeeklyReportStore(tmp_path / "weekly.json", now=datetime(2026, 12, 28, 8).timestamp())
    store.reports[report["id"]] = report
    store.save()
    assert store.set_message("2026-W52", "上周写的话") is True
    assert store.set_response("2026-W52", "some", "我做了些") is True
    next_secret = "只给完整版看的下一句"
    assert store.set_message("2026-W53", next_secret) is True
    page = WeeklyPage(store)
    notices: list[tuple[str, bool]] = []
    page.notice.connect(lambda message, ok: notices.append((message, ok)))
    try:
        page.refresh()
        assert page.view_key == "2026-W52"
        md = tmp_path / "周报.md"
        html_path = tmp_path / "周报.html"
        png = tmp_path / "周报.png"
        assert page.export_to(md) is True
        assert page.export_to(html_path) is True
        assert page.export_to(png, fmt="png") is True
        assert "这一周，我回应" in md.read_text(encoding="utf-8")
        assert next_secret in md.read_text(encoding="utf-8")
        assert "<!doctype html>" in html_path.read_text(encoding="utf-8")
        assert "WPS &lt;文字&gt;" in html_path.read_text(encoding="utf-8")
        from PySide6.QtGui import QImage

        image = QImage(str(png))
        assert not image.isNull() and image.width() == 1080 and image.height() > 1000

        # 导出选项真正作用于三种格式，而不是只写在对话框里。
        assert (
            page.export_to(
                html_path,
                fmt="html",
                include_messages=False,
                include_tool_names=False,
            )
            is True
        )
        private = html_path.read_text(encoding="utf-8")
        assert "WPS" not in private and "上周写的话" not in private and next_secret not in private
        assert "codex" not in private and "已按导出设置隐藏具体" in private
        assert page.export_to(md, fmt="md", include_messages=False, include_tool_names=False) is True
        private_md = md.read_text(encoding="utf-8")
        assert "上周写的话" not in private_md and next_secret not in private_md
        assert "WPS" not in private_md and next_secret not in private_md
        assert (
            page.export_to(
                png,
                fmt="png",
                include_messages=False,
                include_tool_names=False,
            )
            is True
        )
        assert not QImage(str(png)).isNull()
        assert notices and all(ok for _, ok in notices)
    finally:
        page.deleteLater()
        qapp.processEvents()


def test_export_dialog_formats_controls_and_cancel(qapp):
    assert [row[0] for row in EXPORT_FORMATS] == ["md", "html", "png"]
    dialog = WeeklyExportDialog(include_messages=False, include_tool_names=True)
    try:
        assert dialog.selected_format is None
        assert dialog.include_messages is False
        assert dialog.include_tool_names is True
        dialog.messages_checkbox.setChecked(True)
        dialog.tools_checkbox.setChecked(False)
        assert dialog.include_messages is True and dialog.include_tool_names is False
        dialog.format_buttons["html"].click()
        assert dialog.selected_format == "html" and dialog.result() == QDialog.Accepted
    finally:
        dialog.deleteLater()
        qapp.processEvents()
    cancelled = WeeklyExportDialog()
    try:
        assert cancelled.selected_format is None
        assert cancelled.include_messages is True and cancelled.include_tool_names is True
    finally:
        cancelled.deleteLater()
        qapp.processEvents()
