"""音效播放器：四个事件共用一条通道，带节流，非 Windows 静默降级。

音色本身由 `core/sound_kit` 合成，这里只负责"什么时候该响、响多响、别叠在一起"。

## 为什么要有节流

`winsound.PlaySound(..., SND_ASYNC)` 是单通道：后一个音会掐掉前一个。
三个 agent 同时完成时如果不合并，用户听到的是被切成碎片的"叮、叮、咣"，
像程序在发抖。所以每个事件有最小间隔，全局还有一道 0.6 秒的闸——
宁可少响一声，也不要响成一团。

## 为什么合成放在首次播放

四个音合起来约 0.2 秒的 Python 计算。放在启动路径里会拖慢第一帧，
放在首次播放里最多让第一声晚 0.2 秒；主窗口还会在空闲时调 `warm_up()` 预热。
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Dict, Optional

from core import sound_kit


class SoundKit:
    """惰性缓存的音效播放器。"""

    # 每个事件的最小间隔（秒）。都比自身时长大一截，避免自己掐自己的尾音。
    MIN_GAP: Dict[str, float] = {"tap": 5.0, "chime": 1.6, "chord": 2.4, "knocks": 6.0}
    # 任意两个音之间的全局间隔：不同事件也不许叠着响
    ANY_GAP = 0.6

    def __init__(self, data_dir: Path):
        self._data_dir = Path(data_dir)
        self._paths: Dict[str, Path] = {}
        self._last: Dict[str, float] = {}
        self._last_any = 0.0
        self._volume = "normal"

    # ---------- 准备 ----------

    @property
    def supported(self) -> bool:
        return sys.platform == "win32"

    def set_volume(self, volume: str) -> None:
        """换音量档：文件名带档位，切换只是换一张表，不用重算已生成的那套。"""
        volume = volume if volume in sound_kit.VOLUMES else "normal"
        if volume == self._volume:
            return
        self._volume = volume
        self._paths = {}

    def warm_up(self) -> None:
        """空闲时预生成四个音，免得第一次完成提示晚半拍。"""
        if not self.supported:
            return
        try:
            self._paths.update(sound_kit.ensure_all(self._data_dir, self._volume))
        except Exception:
            return

    def _path(self, event: str) -> Optional[Path]:
        path = self._paths.get(event)
        if path is not None and path.exists():
            return path
        try:
            path = sound_kit.wav_path(self._data_dir, event, self._volume)
            if not path.exists():
                sound_kit.write_wav(path, event, self._volume)
            self._paths[event] = path
            return path
        except Exception:
            return None

    # ---------- 播放 ----------

    def play(self, event: str, force: bool = False) -> bool:
        """响一声。返回是否真的响了（被节流挡掉也算没响）。

        `force=True` 给设置页的「试听」用：忽略节流，但照旧更新计时，
        免得刚试听完又叠一声真实的提示。
        """
        if not self.supported or event not in sound_kit.EVENTS:
            return False
        now = time.monotonic()
        if not force:
            if now - self._last_any < self.ANY_GAP:
                return False
            if now - self._last.get(event, 0.0) < self.MIN_GAP.get(event, 1.0):
                return False
        path = self._path(event)
        if path is None:
            return False
        try:
            import winsound

            winsound.PlaySound(
                str(path), winsound.SND_FILENAME | winsound.SND_ASYNC
            )
        except Exception:
            # 播放失败静默降级：声音是附加能力，绝不影响主流程
            return False
        self._last[event] = now
        self._last_any = now
        return True
