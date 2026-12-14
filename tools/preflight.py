"""提交前快检：编译 → pytest → 离屏自检。

用法：python tools/preflight.py [--skip-ui]
退出码 0 表示全部通过。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(label: str, args: list[str], env: dict[str, str] | None = None) -> bool:
    print(f"\n== {label} ==")
    completed = subprocess.run(
        args,
        cwd=str(ROOT),
        env={**os.environ, **(env or {})},
    )
    ok = completed.returncode == 0
    print(f"-- {label}: {'通过' if ok else '失败'}")
    return ok


def main() -> int:
    skip_ui = "--skip-ui" in sys.argv
    steps: list[tuple[str, list[str], dict[str, str] | None]] = [
        (
            "编译检查",
            [
                sys.executable,
                "-m",
                "compileall",
                "-q",
                "main.py",
                "core",
                "ui",
                "tools",
                "tests",
            ],
            None,
        ),
        ("单元测试", [sys.executable, "-m", "pytest", "-q"], None),
    ]
    if not skip_ui:
        steps.append(
            (
                "离屏 UI 自检",
                [sys.executable, "tools/selfcheck.py"],
                {"QT_QPA_PLATFORM": "offscreen"},
            )
        )

    results = [run(label, args, env) for label, args, env in steps]
    print("\n全部通过" if all(results) else "\n存在失败项")
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
