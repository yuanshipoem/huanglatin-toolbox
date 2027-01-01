from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_update_health_check_exits_cleanly_without_user_data(tmp_path: Path):
    """升级自检必须轻量返回 0；不能启动主窗口或依赖用户数据。

    旧实现把 --update-health-check 送进完整主窗口，实测退出时发生原生
    Qt abort（0xC0000409），worker 虽然已拿到回执仍会判失败并回滚新版。
    这里令 --data-dir 指向一个普通文件，并验证自检仍可完成：任何启动
    主窗口/读取用户数据的回归都过不了这个测试。
    """
    cache = tmp_path / "cache"
    token = "0123456789abcdef0123456789abcdef"
    blocked_data_dir = tmp_path / "not-a-directory"
    blocked_data_dir.write_text("occupied", encoding="utf-8")
    env = {
        **os.environ,
        "QT_QPA_PLATFORM": "offscreen",
        "HUANGLATIN_UPDATE_CACHE": str(cache),
        "HUANGLATIN_INSTANCE_KEY": f"huanglatin-health-test-{os.getpid()}",
    }
    completed = subprocess.run(
        [
            sys.executable,
            str(PROJECT_ROOT / "main.py"),
            "--update-health-check",
            token,
            "--data-dir",
            str(blocked_data_dir),
        ],
        cwd=str(PROJECT_ROOT),
        env=env,
        capture_output=True,
        timeout=25,
    )
    assert completed.returncode == 0, completed.stderr.decode("utf-8", "replace")[-1000:]
    receipt = cache / "health" / f"{token}.json"
    payload = json.loads(receipt.read_text(encoding="utf-8"))
    assert payload["token"] == token and payload["ok"] is True and payload["pid"] > 0
    assert payload["parent_pid"] > 0 and payload["parent_pid"] != payload["pid"]
