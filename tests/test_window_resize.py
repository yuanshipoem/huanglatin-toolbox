from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollBar,
    QSpinBox,
    QWidget,
)

from ui.main_window import (
    is_interactive_resize_child,
    resize_cursor_for,
    resize_edges_at,
    resized_window_geometry,
)
from ui.theme import stylesheet


def test_resize_edges_include_inner_grab_zone_and_outer_halo():
    visible = QRect(0, 0, 800, 600)
    assert resize_edges_at(QPoint(0, 300), visible) == Qt.LeftEdge
    assert resize_edges_at(QPoint(7, 300), visible) == Qt.LeftEdge
    assert not resize_edges_at(QPoint(8, 300), visible)
    assert resize_edges_at(QPoint(799, 300), visible) == Qt.RightEdge
    assert resize_edges_at(QPoint(792, 300), visible) == Qt.RightEdge
    assert not resize_edges_at(QPoint(791, 300), visible)
    assert resize_edges_at(QPoint(400, 0), visible) == Qt.TopEdge
    assert resize_edges_at(QPoint(400, 599), visible) == Qt.BottomEdge
    assert resize_edges_at(QPoint(400, 592), visible) == Qt.BottomEdge
    assert not resize_edges_at(QPoint(400, 591), visible)

    # 透明投影的 2px 不算可见框，但可以向外多容一点方便抓边。
    assert resize_edges_at(QPoint(-2, -2), visible) == Qt.LeftEdge | Qt.TopEdge
    assert resize_edges_at(QPoint(801, 601), visible) == Qt.RightEdge | Qt.BottomEdge
    assert not resize_edges_at(QPoint(-3, 300), visible)
    assert not resize_edges_at(QPoint(802, 300), visible)
    assert not resize_edges_at(QPoint(400, 300), visible)
    assert not resize_edges_at(QPoint(900, 300), visible)
    assert not resize_edges_at(QPoint(0, 0), QRect())
    assert not resize_edges_at(QPoint(0, 0), visible, grab=0)


def test_resize_edges_respect_nonzero_visible_rect():
    visible = QRect(26, 20, 800, 600)
    assert resize_edges_at(QPoint(26, 300), visible) == Qt.LeftEdge
    assert resize_edges_at(QPoint(825, 619), visible) == Qt.RightEdge | Qt.BottomEdge
    assert not resize_edges_at(QPoint(0, 0), visible)


def test_resize_cursor_follows_edge_and_diagonal_direction():
    assert resize_cursor_for(Qt.Edge(0)) is None
    assert resize_cursor_for(Qt.LeftEdge) == Qt.SizeHorCursor
    assert resize_cursor_for(Qt.RightEdge) == Qt.SizeHorCursor
    assert resize_cursor_for(Qt.TopEdge) == Qt.SizeVerCursor
    assert resize_cursor_for(Qt.BottomEdge) == Qt.SizeVerCursor
    assert resize_cursor_for(Qt.LeftEdge | Qt.TopEdge) == Qt.SizeFDiagCursor
    assert resize_cursor_for(Qt.RightEdge | Qt.BottomEdge) == Qt.SizeFDiagCursor
    assert resize_cursor_for(Qt.RightEdge | Qt.TopEdge) == Qt.SizeBDiagCursor
    assert resize_cursor_for(Qt.LeftEdge | Qt.BottomEdge) == Qt.SizeBDiagCursor


def test_resize_pins_opposite_edges_when_expanding_or_moving_left_top():
    start = QRect(100, 100, 800, 600)
    right = resized_window_geometry(start, Qt.RightEdge, QPoint(30, 70), 500, 400)
    assert right == QRect(100, 100, 830, 600)
    bottom = resized_window_geometry(start, Qt.BottomEdge, QPoint(70, 25), 500, 400)
    assert bottom == QRect(100, 100, 800, 625)

    left = resized_window_geometry(start, Qt.LeftEdge, QPoint(30, 70), 500, 400)
    assert left == QRect(130, 100, 770, 600)
    assert left.right() == start.right()
    top = resized_window_geometry(start, Qt.TopEdge, QPoint(30, 20), 500, 400)
    assert top == QRect(100, 120, 800, 580)
    assert top.bottom() == start.bottom()

    grown = resized_window_geometry(start, Qt.LeftEdge | Qt.TopEdge, QPoint(-30, -20), 500, 400)
    assert grown == QRect(70, 80, 830, 620)
    assert grown.right() == start.right() and grown.bottom() == start.bottom()
    shrunk = resized_window_geometry(start, Qt.RightEdge | Qt.BottomEdge, QPoint(-30, -20), 500, 400)
    assert shrunk == QRect(100, 100, 770, 580)


def test_resize_stops_at_minimum_without_moving_pinned_side():
    start = QRect(100, 100, 800, 600)
    right = resized_window_geometry(start, Qt.RightEdge, QPoint(-900, 0), 500, 400)
    assert right == QRect(100, 100, 500, 600)
    bottom = resized_window_geometry(start, Qt.BottomEdge, QPoint(0, -900), 500, 400)
    assert bottom == QRect(100, 100, 800, 400)
    left = resized_window_geometry(start, Qt.LeftEdge, QPoint(900, 0), 500, 400)
    assert left == QRect(400, 100, 500, 600)
    assert left.right() == start.right()
    top = resized_window_geometry(start, Qt.TopEdge, QPoint(0, 900), 500, 400)
    assert top == QRect(100, 300, 800, 400)
    assert top.bottom() == start.bottom()


def test_resize_never_steals_clicks_from_controls_at_the_edge(qapp):
    controls = [QPushButton(), QLineEdit(), QScrollBar(), QComboBox(), QSpinBox()]
    try:
        assert all(is_interactive_resize_child(control) for control in controls)
    finally:
        for control in controls:
            control.deleteLater()
    surfaces = [QWidget(), QFrame(), QLabel("plain")]
    try:
        assert not any(is_interactive_resize_child(surface) for surface in surfaces)
    finally:
        for surface in surfaces:
            surface.deleteLater()
    assert not is_interactive_resize_child(None)


def test_content_layer_stays_transparent_for_rounded_window_corners():
    qss = stylesheet()
    assert "QWidget#content { background: transparent; }" in qss
    assert "QFrame#container {" in qss
    container = qss.split("QFrame#container {", 1)[1].split("}", 1)[0]
    assert "border-radius: 12px;" in container
    assert "background:" in container
