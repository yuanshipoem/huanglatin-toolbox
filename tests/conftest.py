from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# 无显示器环境（CI / 无桌面终端）也能跑 Qt 单测
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session")
def qapp_args():
    return []
