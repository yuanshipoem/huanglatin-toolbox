from __future__ import annotations

from PySide6.QtCore import QRect

from ui.main_window import fit_window_geometry


def test_fit_window_geometry_keeps_visible_rect():
    available = QRect(0, 0, 1920, 1040)
    rect = QRect(100, 80, 1200, 760)
    assert fit_window_geometry(rect, available, 980, 640) == rect


def test_fit_window_geometry_recenters_off_screen_window():
    available = QRect(0, 0, 1920, 1040)
    rect = QRect(2600, 1400, 1000, 700)
    fitted = fit_window_geometry(rect, available, 980, 640)
    assert available.contains(fitted)
    assert fitted.center() == available.center()


def test_fit_window_geometry_clamps_partial_overlap_and_size():
    available = QRect(0, 0, 1366, 728)
    rect = QRect(1200, 600, 1800, 1200)
    fitted = fit_window_geometry(rect, available, 980, 640)
    assert available.contains(fitted)
    assert fitted.width() == 1366
    assert fitted.height() == 728


def test_fit_window_geometry_enforces_minimum_when_screen_allows():
    available = QRect(0, 0, 1920, 1040)
    rect = QRect(10, 10, 300, 200)
    fitted = fit_window_geometry(rect, available, 980, 640)
    assert fitted.width() == 980
    assert fitted.height() == 640
