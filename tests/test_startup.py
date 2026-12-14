from __future__ import annotations

import time

from ui.splash import SplashScreen


def test_splash_progress_is_monotonic_and_reports_stage(qapp):
    splash = SplashScreen()
    splash.advance(0.5, "载入分类与工具")
    first = splash._prog
    assert first > 0.0
    assert splash._stage_text == "载入分类与工具"

    splash.advance(0.2, "装配首页")
    assert splash._prog >= first
    assert splash._stage_text == "装配首页"

    splash.advance(2.0, "")
    assert splash._prog <= 0.92


def test_splash_finishes_after_ready_and_min_show(qapp):
    splash = SplashScreen()
    splash._t0 = time.monotonic() - 5.0
    splash.mark_ready()
    splash._ready_at = time.monotonic() - 2.0
    splash._tick()
    assert splash._done is True
    assert splash._fade_progress == 1.0


def test_finish_now_lets_tick_end_immediately(qapp):
    splash = SplashScreen()
    splash._t0 = time.monotonic()
    splash.finish_now()
    splash._ready_at = time.monotonic() - 2.0
    splash._t0 = time.monotonic() - 2.0
    splash._tick()
    assert splash._done is True
