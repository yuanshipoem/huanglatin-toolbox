"""JSON 落盘与读取：原子写、上一版备份、坏文件隔离。

这一层只处理"文件本身"，不认识 Tool / Category 这些业务对象——
数据怎么组织由 models 决定，文件怎么写在这里收敛，避免每处各自 open()。

为什么不用 `json.dump` 直接覆写：
写一半断电或双开并发，目标文件会变成截断的 JSON，下次启动直接解析失败。
这里改成「临时文件 → fsync → 备份旧版 → os.replace」，
`os.replace` 在同一分区上是原子的，读者要么看到旧内容，要么看到新内容。
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


def atomic_write_json(path: str | Path, payload: Any, *, keep_backup: bool = True) -> None:
    """原子写入 JSON：先写 .tmp 并落盘，再替换目标文件。

    普通数据默认把旧版本留成 .bak；剪贴板等敏感数据传 keep_backup=False，
    避免过期/自动淘汰后旧明文又躺到备份里。
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    backup = target.with_name(target.name + ".bak")

    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.flush()
        # 不 fsync 的话，断电时可能"替换成功但内容还在页缓存里"
        os.fsync(handle.fileno())

    if keep_backup and target.exists():
        try:
            shutil.copy2(target, backup)
        except OSError:
            pass  # 备份是加分项，失败不该阻止本次写入

    os.replace(tmp, target)


def quarantine(path: str | Path) -> Optional[Path]:
    """把损坏的文件改名留档，返回新路径；无法改名时返回 None。"""
    source = Path(path)
    if not source.exists():
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = source.with_name(f"{source.stem}.corrupt-{stamp}{source.suffix}")
    counter = 2
    while target.exists():
        target = source.with_name(f"{source.stem}.corrupt-{stamp}-{counter}{source.suffix}")
        counter += 1
    try:
        source.replace(target)
    except OSError:
        return None
    return target


def read_json_object(path: str | Path) -> Tuple[Optional[Dict[str, Any]], str]:
    """读取一个 JSON 对象，失败时返回 (None, 原因)。

    原因文案直接面向用户（会出现在启动提示里），所以写成人话，
    并带上文件名——用户能在文件管理器里一眼找到是哪个文件出了问题。
    """
    target = Path(path)
    if not target.exists():
        return None, f"文件不存在：{target.name}"
    try:
        with target.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        return None, f"{target.name} 内容损坏（第 {exc.lineno} 行）"
    except OSError as exc:
        return None, f"{target.name} 无法读取：{exc}"
    except UnicodeDecodeError:
        return None, f"{target.name} 不是 UTF-8 文本"
    if not isinstance(data, dict):
        return None, f"{target.name} 结构异常（顶层不是对象）"
    return data, ""
