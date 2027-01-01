from __future__ import annotations

import gc
import os
import sys
from pathlib import Path

import pytest

# 无显示器环境（CI / 无桌面终端）也能跑 Qt 单测
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def _collect_test_cycles():
    """Reclaim cyclic PySide wrappers before the next test starts event work.

    GUI tests deliberately create detached windows and signal connections.  CPython
    leaves cycles alive until a generation collection; if one happens inside
    pytest-qt's event pump while Qt still owns wrappers from the previous test,
    the offscreen platform can hit a native access violation.  Collecting after
    each test keeps that teardown deterministic, without changing the widgets or
    timers a test uses while it is running.
    """

    yield
    gc.collect()


@pytest.fixture(scope="session")
def qapp_args():
    return []
