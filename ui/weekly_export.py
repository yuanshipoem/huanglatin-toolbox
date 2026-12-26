"""周报的带走方式：离线可打印页、一页图片，以及共用的导出选项。

只消费已经生成的周报快照与用户主动写下的留言/回应；不读取原始会话、文件路径或剪贴板。
"""

from __future__ import annotations

import html
import math
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QCheckBox, QDialog, QFrame, QLabel, QPushButton, QVBoxLayout, QWidget

from core.weekly import format_duration, public_headline, report_summary, response_label

from .theme import CREAM, Theme, app_font

APP_NAME = "黄拉丁工具箱"
EXPORT_FORMATS: Tuple[Tuple[str, str, str], ...] = (
    ("md", "Markdown 文档", ".md · 方便编辑或粘贴到别处"),
    ("html", "可打印页", ".html · 用浏览器打开，可打印或存为 PDF"),
    ("png", "一页图片", ".png · 无需软件，直接查看或分享"),
)


def _escape(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


def _date_cn(day: str) -> str:
    try:
        parsed = datetime.strptime(day, "%Y-%m-%d")
    except (TypeError, ValueError):
        return str(day or "")
    return f"{parsed.month} 月 {parsed.day} 日"


def _updated_text(report: Mapping[str, Any]) -> str:
    raw = report.get("updated_at")
    try:
        timestamp = datetime.fromisoformat(raw).timestamp() if isinstance(raw, str) else float(raw or 0)
    except (TypeError, ValueError, OverflowError, OSError):
        timestamp = 0.0
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(timestamp)) if timestamp > 0 else "--"


def _week_heading(report: Mapping[str, Any]) -> Tuple[str, str, str]:
    year = int(report.get("year") or 0)
    week = int(report.get("week") or 0)
    day_range = (
        f"{_date_cn(str(report.get('start_date') or ''))}—"
        f"{_date_cn(str(report.get('end_date') or ''))}"
    )
    return year, week, day_range


def _response_data(
    report: Mapping[str, Any], response: Optional[Mapping[str, Any]], include_messages: bool
) -> Tuple[str, str]:
    if not include_messages:
        return "", ""
    # 调用方传入的就是本周的回应；没有上周留言时也不让回应冒充对白。
    if not str(report.get("from_previous_message") or "").strip():
        return "", ""
    source = response or {}
    status = response_label(source.get("status"))
    text = str(source.get("text") or "").strip()
    return status, text


def _safe_next_message(next_message: str, include_messages: bool) -> str:
    if not include_messages:
        return ""
    return str(next_message or "").strip()


def build_printable_html(
    report: Mapping[str, Any],
    *,
    response: Optional[Mapping[str, Any]] = None,
    next_message: str = "",
    app_name: str = APP_NAME,
    include_messages: bool = True,
    include_tool_names: bool = True,
) -> str:
    """生成完全离线、没有脚本依赖的可打印周报。所有用户文字都经过 HTML 转义。"""
    year, week, day_range = _week_heading(report)
    title = f"{app_name} · {year} 年第 {week} 周回顾"
    headline = public_headline(report, include_tool_names=include_tool_names)
    from_previous = str(report.get("from_previous_message") or "").strip() if include_messages else ""
    response_status, response_text = _response_data(report, response, include_messages)
    next_note = _safe_next_message(next_message, include_messages)
    tools = report.get("tools") or {}
    writing = report.get("writing") or {}
    agent = report.get("agent") or {}

    quote_html = ""
    if from_previous or response_status or response_text:
        bits: List[str] = []
        if from_previous:
            bits.append(
                '<div class="quote-kicker">上周留给这一周的话</div>'
                f'<blockquote>{_escape(from_previous)}</blockquote>'
            )
        if response_status or response_text:
            resp_bits = []
            if response_status:
                resp_bits.append(f'<span class="response-chip">{_escape(response_status)}</span>')
            if response_text:
                resp_bits.append(f'<p class="response-text">{_escape(response_text)}</p>')
            bits.append('<div class="response"><div class="response-title">这一周，我的回应</div>' + "".join(resp_bits) + "</div>")
        quote_html = '<div class="note">' + "".join(bits) + "</div>"

    partial_html = ""
    if report.get("coverage_partial"):
        partial_html = f'<div class="coverage">覆盖提示 · {_escape(report.get("coverage_note"))}</div>'

    top_items = [item for item in (tools.get("top") or []) if isinstance(item, Mapping)]
    if include_tool_names:
        if top_items:
            tool_extra = "最常用 · " + " · ".join(
                f"{_escape(item.get('name') or '已删除的工具')} {int(item.get('launches') or 0)} 次"
                for item in top_items[:3]
            )
        else:
            tool_extra = "这一周还没有工具运行记录"
    else:
        tool_extra = "已按导出设置隐藏具体工具名称" if top_items else "这一周还没有工具运行记录"

    providers = [(str(name), int(count or 0)) for name, count in (agent.get("providers") or [])]
    if include_tool_names:
        if providers:
            agent_extra = "会话来源 · " + " · ".join(f"{_escape(name)} {count} 个" for name, count in providers[:3])
        else:
            agent_extra = "仅计入开启会话监视后观察到的活动"
    else:
        agent_extra = "已按导出设置隐藏具体来源名称" if providers else "仅计入开启会话监视后观察到的活动"

    tool_count = f"{int(tools.get('launches') or 0):,}"
    word_count = f"{int(writing.get('words') or 0):,}"
    task_count = f"{int(agent.get('completed') or 0):,}"
    metrics_html = f"""
      <section class="metrics" aria-label="三组活动事实">
        <article class="metric">
          <div class="metric-name">工具使用</div>
          <div class="metric-value{' long' if len(tool_count) >= 9 else ''}"><strong>{tool_count}</strong><span>次启动</span></div>
          <p class="metric-detail">运行 {_escape(format_duration(float(tools.get('seconds') or 0)))} · 用过 {int(tools.get('tools_used') or 0)} 个工具</p>
          <p class="metric-extra">{tool_extra}</p>
        </article>
        <article class="metric">
          <div class="metric-name">Word 写作 <span>新增</span></div>
          <div class="metric-value{' long' if len(word_count) >= 9 else ''}"><strong>{word_count}</strong><span>字</span></div>
          <p class="metric-detail">写作 {_escape(format_duration(float(writing.get('seconds') or 0)))} · {int(writing.get('active_days') or 0)} 天有写作</p>
          <p class="metric-extra">只统计可读的 Word / 文本文件，不是总写作时长</p>
        </article>
        <article class="metric">
          <div class="metric-name">Agent 活动 <span>完成</span></div>
          <div class="metric-value{' long' if len(task_count) >= 9 else ''}"><strong>{task_count}</strong><span>项任务</span></div>
          <p class="metric-detail">观察到 {int(agent.get('sessions') or 0)} 个会话 · 忙碌 {_escape(format_duration(float(agent.get('busy_seconds') or 0)))}</p>
          <p class="metric-extra">{_escape(agent_extra)}</p>
        </article>
      </section>
    """

    rhythm_rows = [row for row in (report.get("rhythm") or []) if isinstance(row, Mapping)]
    active_days = sum(1 for row in rhythm_rows if row.get("active"))
    day_cells: List[str] = []
    for row in rhythm_rows:
        active = bool(row.get("active"))
        day_cells.append(
            f'<div class="day{" active" if active else ""}" title="{_escape(row.get("weekday"))} {"有记录" if active else "没有记录"}">'
            f'<span class="weekday">{_escape(row.get("weekday"))}</span>'
            f'<i aria-hidden="true"></i>'
            f'<span class="day-state">{"有记录" if active else "休息"}</span></div>'
        )
    rhythm_html = f"""
      <section class="card rhythm-card">
        <div class="card-head"><h2>一周节律</h2><span class="aside">只标记有无记录，不比较多少 · {active_days} / 7 天</span></div>
        <div class="rhythm">{''.join(day_cells)}</div>
      </section>
    """

    comparisons = [item for item in (report.get("comparisons") or []) if isinstance(item, Mapping)]
    compare_html = ""
    if comparisons:
        rows_html: List[str] = []
        for item in comparisons:
            rows_html.append(
                '<div class="compare-row"><span class="dash">—</span>'
                f'<span class="compare-label">{_escape(item.get("label"))}</span>'
                f'<span class="compare-summary">{_escape(item.get("summary"))}</span></div>'
            )
        compare_html = f"""
          <section class="card compare-card">
            <div class="card-head"><h2>和上周相比</h2><span class="aside">同口径 · 相邻两个完整周</span></div>
            {''.join(rows_html)}
          </section>
        """
    else:
        compare_html = """
          <section class="card compare-card">
            <div class="card-head"><h2>和上周相比</h2><span class="aside">同口径 · 相邻两个完整周</span></div>
            <p class="muted-copy">暂无可靠对比。需要本周和上周都是完整记录的自然周，而且同类指标达到最低样本量，量化对比才会出现。</p>
          </section>
        """

    next_html = ""
    if next_note:
        next_html = f"""
          <section class="card next-card">
            <div class="card-head"><h2>给下周留一句话</h2><span class="aside">只作提醒，不自动评分</span></div>
            <p class="next-note">{_escape(next_note)}</p>
          </section>
        """

    footer_coverage = "" if report.get("coverage_partial") else f"{_escape(report.get('coverage_note'))}　"
    footer_text = (
        f"{footer_coverage}更新于 {_updated_text(report)}。"
        "各来源分别统计，不把工具运行、写作和 Agent 忙碌时间相加。已导出的文件不会随重算自动改写。"
    )
    response_css = ""
    css = """
    :root { color-scheme: light; --paper:#FBF6EA; --surface:#FFFDF6; --soft:#F6E9C9; --ink:#3A3426;
      --muted:#6A5F48; --faint:#786A4E; --line:#E5D9B8; --accent:#9A5D10; --accent-fill:#D98A1F; }
    * { box-sizing: border-box; }
    html, body { margin:0; padding:0; }
    body { background:#EFE7D5; color:var(--ink); font-family:"Microsoft YaHei UI","Microsoft YaHei","Noto Sans SC","PingFang SC",sans-serif;
      font-size:13px; line-height:1.65; overflow-wrap:anywhere; -webkit-print-color-adjust:exact; print-color-adjust:exact; }
    .toolbar { max-width:820px; margin:18px auto 10px; display:flex; align-items:center; gap:12px; padding:0 4px; color:var(--muted); font-size:12px; }
    .toolbar span { flex:1; }
    .toolbar button { border:0; border-radius:9px; background:#3A3426; color:#FFF8E8; padding:8px 16px; font:inherit; cursor:pointer; }
    .paper { max-width:820px; margin:0 auto 28px; padding:36px 38px 26px; background:var(--paper);
      border:1px solid #E1D3B0; border-radius:24px; box-shadow:0 16px 40px rgba(75,52,26,.10); }
    .hero { position:relative; overflow:hidden; padding:30px 32px 28px; border:1px solid #EBDAB4; border-radius:20px;
      background:linear-gradient(130deg,#FFFDF6 0%,#FBF3DE 54%,#F3E2B7 100%); }
    .eyebrow { color:var(--accent); font-size:11px; font-weight:700; letter-spacing:1.4px; }
    .brand { position:absolute; right:30px; top:28px; color:var(--faint); font-size:11px; letter-spacing:.6px; }
    h1 { margin:5px 0 0; font-family:"Noto Serif SC","Source Han Serif SC","STSong","SimSun",serif; font-size:28px; line-height:1.35; letter-spacing:.5px; }
    .headline { margin:12px 0 0; font-family:"Noto Serif SC","Source Han Serif SC","STSong","SimSun",serif; font-size:20px; line-height:1.75; font-weight:600; }
    .note { margin-top:18px; padding:14px 16px 13px; border-left:3px solid var(--accent-fill); border-radius:10px; background:rgba(255,253,246,.62); }
    .quote-kicker, .response-title { color:var(--accent); font-size:11px; font-weight:700; }
    blockquote { margin:4px 0 0; font-family:"Noto Serif SC","Source Han Serif SC","STSong","SimSun",serif; font-size:15px; line-height:1.7; white-space:pre-wrap; }
    .response { margin-top:11px; padding-top:10px; border-top:1px solid rgba(58,52,38,.12); }
    .response-chip { display:inline-block; margin-top:5px; padding:2px 12px; border:1px solid #C98520; border-radius:999px; background:#F3DFB0; color:#4D300A; font-size:11px; font-weight:700; }
    .response-text { margin:6px 0 0; color:var(--ink); font-size:13px; white-space:pre-wrap; }
    .coverage { margin-top:13px; color:var(--accent); font-size:11px; }
    .metrics { display:grid; grid-template-columns:repeat(3,1fr); gap:12px; margin-top:14px; }
    .metric { min-height:150px; padding:17px 17px 15px; border:1px solid #EBDFC4; border-radius:16px; background:var(--surface); }
    .metric-name { color:var(--muted); font-size:11px; font-weight:700; letter-spacing:.4px; }
    .metric-name span { color:var(--faint); font-weight:400; }
    .metric-value { display:flex; flex-wrap:wrap; align-items:baseline; gap:0 6px; margin:3px 0 2px; }
    .metric-value strong { font-family:"Noto Serif SC","Source Han Serif SC","STSong","SimSun",serif; font-size:31px; line-height:1.25; font-weight:700; color:var(--ink); }
    .metric-value.long strong { font-size:24px; }
    .metric-value span { color:var(--muted); font-size:11px; white-space:nowrap; }
    .metric-detail { margin:0; font-size:11px; line-height:1.6; color:var(--ink); }
    .metric-extra { margin:5px 0 0; font-size:10px; line-height:1.55; color:var(--faint); }
    .card { margin-top:12px; padding:17px 21px 16px; border:1px solid #E9DFC4; border-radius:16px; background:var(--surface); }
    .card-head { display:flex; align-items:baseline; gap:10px; margin-bottom:8px; }
    .card-head h2 { margin:0; font-family:"Noto Serif SC","Source Han Serif SC","STSong","SimSun",serif; font-size:15px; line-height:1.4; font-weight:700; }
    .card-head .aside { margin-left:auto; color:var(--faint); font-size:10px; white-space:nowrap; }
    .rhythm { display:grid; grid-template-columns:repeat(7,1fr); gap:5px; padding:1px 0 0; }
    .day { display:flex; flex-direction:column; align-items:center; gap:4px; color:var(--faint); }
    .day .weekday { font-size:11px; font-weight:600; }
    .day i { display:block; width:10px; height:10px; border:1.7px solid #D6C59D; border-radius:50%; background:transparent; }
    .day.active .weekday { color:var(--ink); }
    .day.active i { border-color:var(--accent-fill); background:var(--accent-fill); box-shadow:0 0 0 4px rgba(217,138,31,.13); }
    .day-state { font-size:9px; }
    .compare-row { display:flex; align-items:flex-start; gap:9px; padding:6px 0; border-top:1px solid #F0E6D0; font-size:12px; }
    .compare-row:first-of-type { border-top:0; }
    .dash { color:var(--accent); width:12px; flex:none; font-weight:700; }
    .compare-label { width:145px; flex:none; color:var(--muted); overflow-wrap:anywhere; }
    .compare-summary { flex:1; min-width:0; color:var(--ink); overflow-wrap:anywhere; }
    .muted-copy { margin:0; color:var(--faint); font-size:11px; line-height:1.8; }
    .next-note { margin:0; padding:11px 14px; border-radius:10px; background:#FAF1D9; font-family:"Noto Serif SC","Source Han Serif SC","STSong","SimSun",serif; font-size:15px; line-height:1.75; white-space:pre-wrap; overflow-wrap:anywhere; }
    footer { margin-top:15px; padding:0 2px; color:var(--faint); font-size:10px; line-height:1.8; }
    @media (max-width:680px) {
      .paper { margin:0; padding:22px 18px 20px; border-radius:0; border-left:0; border-right:0; }
      .toolbar { padding:0 14px; }
      .hero { padding:24px 21px 22px; } .brand { display:none; }
      .metrics { grid-template-columns:1fr; } .metric { min-height:0; }
      .card-head { flex-wrap:wrap; } .card-head .aside { margin-left:0; white-space:normal; }
      .compare-label { width:92px; }
    }
    @media print {
      @page { size:A4; margin:11mm; }
      body { background:#fff; font-size:10.2pt; line-height:1.55; }
      .toolbar { display:none !important; }
      .paper { max-width:none; width:auto; margin:0; padding:0; border:0; border-radius:0; box-shadow:none; background:#fff; }
      .hero { padding:22px 24px 20px; border-radius:14px; }
      .brand { top:21px; right:23px; }
      h1 { font-size:22pt; }
      .headline { font-size:15.5pt; line-height:1.65; margin-top:8px; }
      .metrics { gap:8px; margin-top:10px; }
      .metric { min-height:0; padding:12px 13px 11px; break-inside:avoid; }
      .metric-value strong { font-size:24pt; }
      .card { margin-top:9px; padding:12px 16px 11px; break-inside:avoid; }
      .card-head { margin-bottom:5px; }
      .note { margin-top:11px; padding:10px 13px; }
      .rhythm { gap:2px; }
      .compare-row { padding:4px 0; }
      footer { margin-top:10px; }
    }
    """
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="generator" content="黄拉丁工具箱 · 本地周报">
  <title>{_escape(title)}</title>
  <style>{css}</style>
</head>
<body>
  <div class="toolbar"><span>本地导出的单页周报 · 不会自动上传</span><button type="button" onclick="window.print()">打印 / 存为 PDF</button></div>
  <main class="paper">
    <header class="hero">
      <div class="eyebrow">WEEK {week:02d} · {_escape(day_range)}</div>
      <div class="brand">{_escape(app_name)}</div>
      <h1>第 {week} 周回顾</h1>
      <p class="headline">{_escape(headline)}</p>
      {quote_html}
      {partial_html}
    </header>
    {metrics_html}
    {rhythm_html}
    {compare_html}
    {next_html}
    <footer>{footer_text}</footer>
  </main>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# 一页图片：QPainter 独立绘制，不截窗口，不受当前主题影响。
# ---------------------------------------------------------------------------


def _ui_font(size: int, bold: bool = False) -> QFont:
    font = QFont()
    font.setFamilies(["Microsoft YaHei UI", "Microsoft YaHei", "Noto Sans SC", "PingFang SC"])
    font.setPixelSize(size)
    font.setWeight(QFont.DemiBold if bold else QFont.Normal)
    return font


def _serif_font(size: int, bold: bool = False) -> QFont:
    font = QFont()
    font.setFamilies(["Noto Serif SC", "Source Han Serif SC", "STSong", "SimSun"])
    font.setPixelSize(size)
    font.setWeight(QFont.DemiBold if bold else QFont.Normal)
    return font


_WRAP_FLAGS = Qt.TextWordWrap | Qt.TextWrapAnywhere


def _measure(text: str, font: QFont, width: float, flags: int = _WRAP_FLAGS) -> float:
    if not text:
        return 0.0
    metrics = QFontMetrics(font)
    rect = metrics.boundingRect(QRectF(0, 0, max(1.0, float(width)), 0.0).toRect(), flags, str(text))
    return float(max(rect.height(), metrics.height()))


def _wrap(
    painter: QPainter,
    text: str,
    x: float,
    y: float,
    width: float,
    font: QFont,
    color: str,
    flags: int = _WRAP_FLAGS | Qt.AlignLeft,
) -> float:
    if not text:
        return y
    painter.setFont(font)
    painter.setPen(QColor(color))
    height = _measure(text, font, width, flags)
    painter.drawText(QRectF(x, y, width, height + 2.0), flags, str(text))
    return y + height


def _rounded(painter: QPainter, x: float, y: float, width: float, height: float, radius: float, fill: Any, border: Any = None) -> None:
    path = QPainterPath()
    path.addRoundedRect(QRectF(x, y, width, height), radius, radius)
    painter.fillPath(path, QColor(fill))
    if border is not None:
        painter.setPen(QPen(QColor(border), 1.2))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)


def _mix_hex(first: str, second: str, amount: float) -> str:
    a, b = QColor(first), QColor(second)
    return QColor(
        round(a.red() + (b.red() - a.red()) * amount),
        round(a.green() + (b.green() - a.green()) * amount),
        round(a.blue() + (b.blue() - a.blue()) * amount),
    ).name()


def _fit_metric_value(value: str, unit: str, inner_width: float) -> Tuple[QFont, float, bool, float]:
    """数字与单位优先同一行；数字很大或卡片很窄时缩小，仍放不下就把单位完整放到下一行。"""
    unit_width = QFontMetrics(_ui_font(20)).horizontalAdvance(unit) + 2.0
    for size in range(48, 29, -2):
        font = _serif_font(size, True)
        number_width = QFontMetrics(font).horizontalAdvance(value)
        if number_width + 10.0 + unit_width <= inner_width:
            return font, float(number_width), False, float(unit_width)
    for size in range(48, 17, -2):
        font = _serif_font(size, True)
        number_width = QFontMetrics(font).horizontalAdvance(value)
        if number_width <= inner_width:
            return font, float(number_width), True, float(unit_width)
    font = _serif_font(18, True)
    metrics = QFontMetrics(font)
    number_width = float(metrics.horizontalAdvance(value))
    if number_width <= inner_width:
        return font, number_width, True, float(unit_width)
    # 字库的紧缩字重并非处处可用（尤其是离屏字体回退）：仍要保留完整数字和
    # 至少 18px 字号，最后才收紧字距把最窄卡里的长数字收回边界内。
    tracking = math.ceil(max(0.0, number_width - inner_width) / max(1, len(value)) * 100.0) / 100.0 + 0.01
    for _ in range(40):
        font.setLetterSpacing(QFont.AbsoluteSpacing, -tracking)
        number_width = float(QFontMetrics(font).horizontalAdvance(value))
        if number_width <= inner_width:
            break
        tracking += 0.25
    return font, number_width, True, float(unit_width)


def render_weekly_image(
    report: Mapping[str, Any],
    *,
    response: Optional[Mapping[str, Any]] = None,
    next_message: str = "",
    app_name: str = APP_NAME,
    include_messages: bool = True,
    include_tool_names: bool = True,
    width: int = 1080,
) -> QImage:
    """绘制一页竖向周报 PNG。内容多时自然向下延展，绝不截断文字。"""
    width = max(760, int(width))
    margin = max(46, round(width * 0.059))
    content_w = width - margin * 2
    palette = CREAM
    paper = "#FBF6EA"
    surface = "#FFFDF6"
    ink = "#3A3426"
    muted = "#6A5F48"
    faint = "#786A4E"
    accent = "#9A5D10"
    accent_fill = "#D98A1F"
    line = "#E9DFC4"

    canvas = QImage(width, 9000, QImage.Format_ARGB32_Premultiplied)
    canvas.fill(QColor(paper))
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.TextAntialiasing, True)

    year, week, day_range = _week_heading(report)
    headline = public_headline(report, include_tool_names=include_tool_names)
    from_previous = str(report.get("from_previous_message") or "").strip() if include_messages else ""
    response_status, response_text = _response_data(report, response, include_messages)
    next_note = _safe_next_message(next_message, include_messages)
    tools = report.get("tools") or {}
    writing = report.get("writing") or {}
    agent = report.get("agent") or {}

    x = float(margin)
    y = float(margin)
    # ---------------- 封面 ----------------
    hero_pad_x = 34.0
    hero_inner_x = x + hero_pad_x
    hero_inner_w = content_w - hero_pad_x * 2
    over_full = f"WEEK {week:02d}   ·   {day_range}"
    headline_h = _measure(headline, _serif_font(34, True), hero_inner_w)
    body_y = float(hero_pad_x) + 34.0  # 相对 hero 顶部的预估
    quote_block_rows: List[Tuple[str, Any]] = []
    if from_previous:
        quote_block_rows.append(("quote_kicker", "上周留给这一周的话"))
        quote_block_rows.append(("quote_text", from_previous))
        quote_block_rows.append(("quote_note", "只原样带回，不替你判断完成没有。"))
    if response_status or response_text:
        quote_block_rows.append(("response_title", "这一周，我的回应"))
        if response_status:
            quote_block_rows.append(("response_status", response_status))
        if response_text:
            quote_block_rows.append(("response_text", response_text))
    quote_extra_h = 0.0
    if quote_block_rows:
        inner_quote_w = hero_inner_w - 32.0
        rows_h = 0.0
        for kind, value in quote_block_rows:
            if kind == "quote_kicker":
                rows_h += _measure(value, _ui_font(20, True), inner_quote_w) + 4.0
            elif kind == "quote_text":
                rows_h += _measure(value, _serif_font(27), inner_quote_w) + 4.0
            elif kind == "quote_note":
                rows_h += _measure(value, _ui_font(19), inner_quote_w) + 2.0
            elif kind == "response_title":
                rows_h += 12.0 + _measure(value, _ui_font(20, True), inner_quote_w) + 6.0
            elif kind == "response_status":
                rows_h += 46.0
            elif kind == "response_text":
                if response_status:
                    rows_h += 3.0
                rows_h += _measure(value, _ui_font(22), inner_quote_w) + 2.0
        quote_extra_h = 16.0 + rows_h + 22.0
    coverage_extra_h = 0.0
    if report.get("coverage_partial"):
        coverage_extra_h = 12.0 + _measure(
            "覆盖提示 · " + str(report.get("coverage_note") or ""), _ui_font(20), hero_inner_w
        ) + 2.0
    hero_h = 34.0 + 27.0 + 8.0 + 57.0 + 12.0 + headline_h + quote_extra_h + coverage_extra_h + 30.0
    # 渐变纸面
    grad = QLinearGradient(x, y, x + content_w, y + hero_h)
    grad.setColorAt(0.0, QColor("#FFFDF6"))
    grad.setColorAt(0.56, QColor("#FBF3DE"))
    grad.setColorAt(1.0, QColor("#F3E2B7"))
    path = QPainterPath()
    path.addRoundedRect(QRectF(x, y, content_w, hero_h), 26.0, 26.0)
    painter.fillPath(path, grad)
    painter.setPen(QPen(QColor("#EBDAB4"), 1.2))
    painter.setBrush(Qt.NoBrush)
    painter.drawPath(path)

    cy = y + 34.0
    # 顶栏品牌名
    painter.setFont(_ui_font(20))
    painter.setPen(QColor(faint))
    painter.drawText(QRectF(x + 32.0, cy, content_w - 64.0, 26.0), Qt.AlignRight | Qt.AlignVCenter, app_name)
    cy = _wrap(painter, over_full, hero_inner_x, cy, hero_inner_w, _ui_font(21, True), accent)
    cy += 8.0
    painter.setFont(_serif_font(47, True))
    painter.setPen(QColor(ink))
    painter.drawText(QRectF(hero_inner_x, cy, hero_inner_w, 60.0), Qt.AlignLeft | Qt.AlignVCenter, f"第 {week} 周回顾")
    cy += 62.0
    cy = _wrap(painter, headline, hero_inner_x, cy, hero_inner_w, _serif_font(34, True), ink)
    if quote_block_rows:
        cy += 16.0
        quote_bg = _mix_hex("#FBF3DE", ink, 0.055)
        inner_x = hero_inner_x
        inner_w = hero_inner_w
        text_x = inner_x + 16.0
        text_w = inner_w - 32.0
        # 先量高度再铺底，保证底色完整包住每一行。
        bh = 13.0
        for kind, value in quote_block_rows:
            if kind == "quote_kicker":
                bh += _measure(value, _ui_font(20, True), text_w) + 4.0
            elif kind == "quote_text":
                bh += _measure(value, _serif_font(27), text_w) + 4.0
            elif kind == "quote_note":
                bh += _measure(value, _ui_font(19), text_w) + 2.0
            elif kind == "response_title":
                bh += 12.0 + _measure(value, _ui_font(20, True), text_w) + 6.0
            elif kind == "response_status":
                bh += 39.0
            elif kind == "response_text":
                if response_status:
                    bh += 3.0
                bh += _measure(value, _ui_font(22), text_w) + 2.0
        bh += 15.0
        _rounded(painter, inner_x, cy, inner_w, bh, 14.0, quote_bg)
        # 左侧竖线
        painter.setPen(QPen(QColor(accent_fill), 3.0))
        painter.drawLine(QPointF(inner_x + 2.0, cy + 14.0), QPointF(inner_x + 2.0, cy + bh - 14.0))
        qy = cy + 13.0
        for kind, value in quote_block_rows:
            if kind == "quote_kicker":
                qy = _wrap(painter, value, text_x, qy, text_w, _ui_font(20, True), accent)
                qy += 4.0
            elif kind == "quote_text":
                qy = _wrap(painter, value, text_x, qy, text_w, _serif_font(27), ink)
                qy += 4.0
            elif kind == "quote_note":
                qy = _wrap(painter, value, text_x, qy, text_w, _ui_font(19), faint)
                qy += 2.0
            elif kind == "response_title":
                qy += 12.0
                painter.setPen(QPen(QColor("#D7C49C"), 1.0))
                painter.drawLine(QPointF(text_x, qy), QPointF(text_x + text_w, qy))
                qy += 8.0
                qy = _wrap(painter, value, text_x, qy, text_w, _ui_font(20, True), accent)
                qy += 6.0
            elif kind == "response_status":
                fm = QFontMetrics(_ui_font(21, True))
                chip_w = float(fm.horizontalAdvance(value)) + 32.0
                _rounded(painter, text_x, qy + 1.0, chip_w, 36.0, 18.0, "#F3DFB0", "#C98520")
                painter.setFont(_ui_font(21, True))
                painter.setPen(QColor("#4D300A"))
                painter.drawText(QRectF(text_x, qy + 1.0, chip_w, 36.0), Qt.AlignCenter, value)
                qy += 39.0
            elif kind == "response_text":
                if response_status:
                    qy += 3.0
                qy = _wrap(painter, value, text_x, qy, text_w, _ui_font(22), ink)
                qy += 2.0
        cy += bh
    if report.get("coverage_partial"):
        cy += 12.0
        cy = _wrap(
            painter,
            "覆盖提示 · " + str(report.get("coverage_note") or ""),
            hero_inner_x,
            cy,
            hero_inner_w,
            _ui_font(20),
            accent,
        )
    y += hero_h + 20.0

    # ---------------- 三组事实 ----------------
    tools_top = [item for item in (tools.get("top") or []) if isinstance(item, Mapping)]
    if include_tool_names:
        tool_extra = (
            "最常用 · " + " · ".join(f"{item.get('name') or '已删除的工具'} {int(item.get('launches') or 0)} 次" for item in tools_top[:3])
            if tools_top
            else "这一周还没有工具运行记录"
        )
    else:
        tool_extra = "已按导出设置隐藏具体工具名称" if tools_top else "这一周还没有工具运行记录"
    providers = [(str(name), int(count or 0)) for name, count in (agent.get("providers") or [])]
    if include_tool_names:
        agent_extra = (
            "会话来源 · " + " · ".join(f"{name} {count} 个" for name, count in providers[:3])
            if providers
            else "仅计入开启会话监视后观察到的活动"
        )
    else:
        agent_extra = "已按导出设置隐藏具体来源名称" if providers else "仅计入开启会话监视后观察到的活动"
    metric_cards = [
        (
            "工具使用",
            f"{int(tools.get('launches') or 0):,}",
            "次启动",
            f"运行 {format_duration(float(tools.get('seconds') or 0))} · 用过 {int(tools.get('tools_used') or 0)} 个工具",
            tool_extra,
        ),
        (
            "Word 写作　新增",
            f"{int(writing.get('words') or 0):,}",
            "字",
            f"写作 {format_duration(float(writing.get('seconds') or 0))} · {int(writing.get('active_days') or 0)} 天有写作",
            "只统计可读的 Word / 文本文件，不是总写作时长",
        ),
        (
            "Agent 活动　完成",
            f"{int(agent.get('completed') or 0):,}",
            "项任务",
            f"观察到 {int(agent.get('sessions') or 0)} 个会话 · 忙碌 {format_duration(float(agent.get('busy_seconds') or 0))}",
            agent_extra,
        ),
    ]
    gap = 14.0
    card_w = (content_w - gap * 2.0) / 3.0
    card_pad_x = 22.0
    card_inner_w = card_w - card_pad_x * 2.0
    metric_contents = []
    max_card_h = 0.0
    for name, value, unit, detail, extra in metric_cards:
        dd_h = _measure(detail, _ui_font(20), card_inner_w)
        ex_h = _measure(extra, _ui_font(18), card_inner_w)
        value_font, num_w, stacked, unit_w = _fit_metric_value(value, unit, card_inner_w)
        unit_line_h = 27.0 if stacked else 0.0
        h = 22.0 + 27.0 + 5.0 + 52.0 + unit_line_h + 5.0 + dd_h + 7.0 + ex_h + 20.0
        metric_contents.append(
            (name, value, unit, detail, extra, dd_h, ex_h, value_font, num_w, stacked, unit_w, unit_line_h)
        )
        max_card_h = max(max_card_h, h)
    max_card_h = max(max_card_h, 230.0)
    for idx, (
        name,
        value,
        unit,
        detail,
        extra,
        dd_h,
        ex_h,
        value_font,
        num_w,
        stacked,
        unit_w,
        unit_line_h,
    ) in enumerate(metric_contents):
        cx = x + idx * (card_w + gap)
        _rounded(painter, cx, y, card_w, max_card_h, 20.0, surface, "#EBDFC4")
        cy = y + 22.0
        cy = _wrap(painter, name, cx + card_pad_x, cy, card_inner_w, _ui_font(20, True), muted)
        cy += 5.0
        unit_font = _ui_font(20)
        painter.setFont(value_font)
        painter.setPen(QColor(ink))
        painter.drawText(QRectF(cx + card_pad_x, cy, num_w + 8.0, 54.0), Qt.AlignLeft | Qt.AlignVCenter, value)
        painter.setFont(unit_font)
        painter.setPen(QColor(muted))
        if stacked:
            painter.drawText(QRectF(cx + card_pad_x, cy + 53.0, card_inner_w, 25.0), Qt.AlignLeft | Qt.AlignVCenter, unit)
        else:
            unit_x = cx + card_pad_x + num_w + 10.0
            painter.drawText(QRectF(unit_x, cy + 8.0, unit_w, 42.0), Qt.AlignLeft | Qt.AlignVCenter, unit)
        cy += 57.0 + unit_line_h
        cy = _wrap(painter, detail, cx + card_pad_x, cy, card_inner_w, _ui_font(20), ink)
        cy += 7.0
        _wrap(painter, extra, cx + card_pad_x, cy, card_inner_w, _ui_font(18), faint)
    y += max_card_h + 18.0

    # ---------------- 节律卡 ----------------
    rhythm_rows = [row for row in (report.get("rhythm") or []) if isinstance(row, Mapping)]
    active_days = sum(1 for row in rhythm_rows if row.get("active"))
    rhythm_h = 172.0
    _rounded(painter, x, y, content_w, rhythm_h, 20.0, surface, line)
    card_pad = 28.0
    cy = y + 22.0
    painter.setFont(_serif_font(28, True))
    painter.setPen(QColor(ink))
    painter.drawText(QRectF(x + card_pad, cy, 200.0, 36.0), Qt.AlignLeft | Qt.AlignVCenter, "一周节律")
    painter.setFont(_ui_font(19))
    painter.setPen(QColor(faint))
    painter.drawText(
        QRectF(x + card_pad, cy, content_w - card_pad * 2.0, 36.0),
        Qt.AlignRight | Qt.AlignVCenter,
        f"只标记有无记录，不比较多少 · {active_days} / 7 天",
    )
    cy += 58.0
    inner_w = content_w - card_pad * 2.0
    centers_y = cy + 12.0
    col_w = inner_w / 7.0
    centers = [x + card_pad + col_w * (idx + 0.5) for idx in range(7)]
    # 细线连接
    painter.setPen(QPen(QColor("#E0D3B3"), 1.6))
    painter.drawLine(QPointF(centers[0], centers_y + 10.0), QPointF(centers[-1], centers_y + 10.0))
    for idx, center_x in enumerate(centers):
        row = rhythm_rows[idx] if idx < len(rhythm_rows) else {}
        active = bool(row.get("active"))
        weekday = str(row.get("weekday") or "--")
        painter.setFont(_ui_font(19, True))
        painter.setPen(QColor(ink if active else faint))
        painter.drawText(QRectF(center_x - col_w / 2.0, cy - 12.0, col_w, 26.0), Qt.AlignCenter, weekday)
        painter.setBrush(QColor(accent_fill) if active else Qt.NoBrush)
        painter.setPen(QPen(QColor(accent_fill) if active else QColor("#D6C59D"), 2.0))
        if active:
            halo = QColor(accent_fill)
            halo.setAlpha(34)
            painter.setPen(Qt.NoPen)
            painter.setBrush(halo)
            painter.drawEllipse(QPointF(center_x, centers_y + 10.0), 15.0, 15.0)
            painter.setBrush(QColor(accent_fill))
        else:
            painter.setBrush(QColor(surface))
        painter.setPen(QPen(QColor(accent_fill) if active else QColor("#D6C59D"), 2.2))
        painter.drawEllipse(QPointF(center_x, centers_y + 10.0), 8.0, 8.0)
        painter.setFont(_ui_font(17))
        painter.setPen(QColor(muted if active else faint))
        painter.drawText(
            QRectF(center_x - col_w / 2.0, centers_y + 36.0, col_w, 26.0),
            Qt.AlignCenter,
            "有记录" if active else "休息",
        )
    y += rhythm_h + 18.0

    # ---------------- 和上周相比 ----------------
    compare_pad = 28.0
    compare_inner_x = x + compare_pad
    compare_inner_w = content_w - compare_pad * 2.0
    comparisons = [item for item in (report.get("comparisons") or []) if isinstance(item, Mapping)]
    compare_header_h = 29.0 + 8.0 + 26.0
    row_heights: List[float] = []
    if comparisons:
        compare_label_x = compare_inner_x + 22.0
        compare_label_w = 202.0
        compare_summary_x = compare_inner_x + 238.0
        compare_summary_w = compare_inner_w - 238.0
        for item in comparisons:
            row_h = max(
                _measure(str(item.get("summary") or ""), _ui_font(22), compare_summary_w),
                _measure(str(item.get("label") or ""), _ui_font(21), compare_label_w),
            ) + 16.0
            row_heights.append(max(row_h, 42.0))
        compare_content_h = sum(row_heights)
    else:
        placeholder = "暂无可靠对比。需要本周和上周都是完整记录的自然周，而且同类指标达到最低样本量，量化对比才会出现。"
        compare_content_h = _measure(placeholder, _ui_font(20), compare_inner_w)
    compare_h = 22.0 + compare_header_h + compare_content_h + 17.0
    _rounded(painter, x, y, content_w, compare_h, 20.0, surface, line)
    cy = y + 22.0
    painter.setFont(_serif_font(28, True))
    painter.setPen(QColor(ink))
    painter.drawText(QRectF(compare_inner_x, cy, 250.0, 36.0), Qt.AlignLeft | Qt.AlignVCenter, "和上周相比")
    painter.setFont(_ui_font(19))
    painter.setPen(QColor(faint))
    painter.drawText(
        QRectF(compare_inner_x, cy, compare_inner_w, 36.0),
        Qt.AlignRight | Qt.AlignVCenter,
        "同口径 · 相邻两个完整周",
    )
    cy += 71.0
    if comparisons:
        for idx, item in enumerate(comparisons):
            if idx:
                painter.setPen(QPen(QColor("#F0E6D0"), 1.2))
                painter.drawLine(QPointF(compare_inner_x, cy), QPointF(compare_inner_x + compare_inner_w, cy))
            row_y = cy + 8.0
            painter.setFont(_ui_font(22, True))
            painter.setPen(QColor(accent))
            painter.drawText(QRectF(compare_inner_x, row_y, 20.0, 34.0), Qt.AlignLeft | Qt.AlignTop, "—")
            _wrap(
                painter,
                str(item.get("label") or ""),
                compare_label_x,
                row_y,
                compare_label_w,
                _ui_font(21),
                muted,
            )
            _wrap(
                painter,
                str(item.get("summary") or ""),
                compare_summary_x,
                row_y,
                compare_summary_w,
                _ui_font(22),
                ink,
            )
            cy += row_heights[idx]
    else:
        _wrap(
            painter,
            "暂无可靠对比。需要本周和上周都是完整记录的自然周，而且同类指标达到最低样本量，量化对比才会出现。",
            compare_inner_x,
            cy,
            compare_inner_w,
            _ui_font(20),
            faint,
        )
    y += compare_h + 18.0

    # ---------------- 给下周的话 ----------------
    if next_note:
        next_card_pad = 28.0
        next_text_w = content_w - next_card_pad * 2.0 - 32.0
        note_h = _measure(next_note, _serif_font(28), next_text_w)
        box_h = note_h + 28.0
        next_h = 22.0 + 36.0 + 10.0 + box_h + 28.0
        _rounded(painter, x, y, content_w, next_h, 20.0, surface, line)
        cy = y + 22.0
        painter.setFont(_serif_font(28, True))
        painter.setPen(QColor(ink))
        painter.drawText(QRectF(x + next_card_pad, cy, 260.0, 36.0), Qt.AlignLeft | Qt.AlignVCenter, "给下周留一句话")
        painter.setFont(_ui_font(19))
        painter.setPen(QColor(faint))
        painter.drawText(
            QRectF(x + next_card_pad, cy, content_w - next_card_pad * 2.0, 36.0),
            Qt.AlignRight | Qt.AlignVCenter,
            "只作提醒，不自动评分",
        )
        cy += 50.0
        _rounded(painter, x + next_card_pad, cy, content_w - next_card_pad * 2.0, box_h, 14.0, "#FAF1D9")
        _wrap(painter, next_note, x + next_card_pad + 18.0, cy + 12.0, next_text_w, _serif_font(28), ink)
        y += next_h + 22.0
    else:
        y += 4.0

    # ---------------- 口径脚注 ----------------
    updated = _updated_text(report)
    footer_coverage = "" if report.get("coverage_partial") else str(report.get("coverage_note") or "")
    footer_lead = f"{footer_coverage}　" if footer_coverage else ""
    footer_text = (
        f"{footer_lead}更新于 {updated}。\n"
        "各来源分别统计，不把工具运行、写作和 Agent 忙碌时间相加。已导出的文件不会随重算自动改写。"
    )
    footer_h = _measure(footer_text, _ui_font(19), content_w - 4.0)
    _wrap(painter, footer_text, x + 2.0, y, content_w - 4.0, _ui_font(19), faint)
    y += footer_h
    painter.end()
    final_h = max(480, int(round(y + margin)))
    final_h = min(final_h, canvas.height())
    return canvas.copy(0, 0, width, final_h)


# ---------------------------------------------------------------------------
# 导出选项对话框
# ---------------------------------------------------------------------------


class WeeklyExportDialog(QDialog):
    """选择格式与隐私选项。只返回选择，写盘仍由 WeeklyPage 统一处理。"""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        include_messages: bool = True,
        include_tool_names: bool = True,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("导出这一周")
        self.setModal(True)
        self.setMinimumWidth(470)
        self.selected_format: Optional[str] = None
        palette = Theme.palette()
        self.setStyleSheet(
            f"QDialog {{ background:{palette.window}; color:{palette.text}; }}"
            f"QLabel {{ color:{palette.text}; background:transparent; }}"
            f"QCheckBox {{ color:{palette.text}; spacing:9px; padding:4px 1px; background:transparent; }}"
        )
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 22)
        root.setSpacing(0)
        heading = QLabel("带走这一周的回顾")
        heading.setFont(app_font(18, True))
        root.addWidget(heading)
        root.addSpacing(5)
        subtitle = QLabel("选择内容、格式和保存位置。文件只留在本机，不会自动上传或发布。")
        subtitle.setWordWrap(True)
        subtitle.setFont(app_font(11))
        subtitle.setStyleSheet(f"color:{palette.text_secondary};")
        root.addWidget(subtitle)
        root.addSpacing(18)

        section = QLabel("内容")
        section.setFont(app_font(10, True))
        section.setStyleSheet(f"color:{palette.accent_on_soft or palette.accent};")
        root.addWidget(section)
        root.addSpacing(5)
        options = QFrame()
        options.setStyleSheet(
            f"QFrame {{ background:{palette.surface}; border:1px solid {palette.border}; border-radius:12px; }}"
        )
        options_layout = QVBoxLayout(options)
        options_layout.setContentsMargins(16, 12, 16, 12)
        options_layout.setSpacing(6)
        self.messages_checkbox = QCheckBox("包含我写的留言与回应")
        self.messages_checkbox.setChecked(bool(include_messages))
        self.tools_checkbox = QCheckBox("包含具体工具名称与 Agent 来源")
        self.tools_checkbox.setChecked(bool(include_tool_names))
        self.messages_checkbox.setToolTip("关闭后，不导出上周带回的话、本周的回应和给下周的留言。")
        self.tools_checkbox.setToolTip("关闭后，工具名与 Agent 来源会用“已隐藏”代替，数字与字数不受影响。")
        options_layout.addWidget(self.messages_checkbox)
        options_layout.addWidget(self.tools_checkbox)
        root.addWidget(options)
        root.addSpacing(6)
        privacy_note = QLabel("原始会话、文档路径、短信和通知内容从不会写进周报。")
        privacy_note.setWordWrap(True)
        privacy_note.setFont(app_font(10))
        privacy_note.setStyleSheet(f"color:{palette.text_tertiary};")
        root.addWidget(privacy_note)
        root.addSpacing(17)

        fmt_title = QLabel("格式")
        fmt_title.setFont(app_font(10, True))
        fmt_title.setStyleSheet(f"color:{palette.accent_on_soft or palette.accent};")
        root.addWidget(fmt_title)
        root.addSpacing(7)
        self.format_buttons: Dict[str, QPushButton] = {}
        for key, title, description in EXPORT_FORMATS:
            button = QPushButton(f"{title}　·　{description}")
            button.setObjectName("weeklyExportFormat")
            button.setFixedHeight(45)
            button.setCursor(Qt.PointingHandCursor)
            button.setFont(app_font(12))
            button.setStyleSheet(
                f"QPushButton#weeklyExportFormat {{ text-align:left; padding:0 15px; color:{palette.text}; "
                f"background:{palette.surface}; border:1px solid {palette.border}; border-radius:10px; }}"
                f"QPushButton#weeklyExportFormat:hover {{ background:{palette.surface_hover}; "
                f"border-color:{palette.accent}; }}"
                f"QPushButton#weeklyExportFormat:focus {{ border:1px solid {palette.accent}; }}"
            )
            button.clicked.connect(lambda _checked=False, value=key: self._choose(value))
            self.format_buttons[key] = button
            root.addWidget(button)
            root.addSpacing(7)
        root.addSpacing(7)
        bottom = QVBoxLayout()
        cancel = QPushButton("取消")
        cancel.setFixedHeight(34)
        cancel.setCursor(Qt.PointingHandCursor)
        from .theme import style_control

        style_control(cancel, "quiet")
        cancel.clicked.connect(self.reject)
        bottom.addWidget(cancel)
        root.addLayout(bottom)

    def _choose(self, fmt: str) -> None:
        self.selected_format = fmt
        self.accept()

    @property
    def include_messages(self) -> bool:
        return self.messages_checkbox.isChecked()

    @property
    def include_tool_names(self) -> bool:
        return self.tools_checkbox.isChecked()
