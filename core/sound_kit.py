"""agent 监视音效：一套由同一台"合成器"发出的四个短音。

## 为什么是合成，不是采样

采样要往仓库里塞几个 wav，各有各的录音环境、底噪和响度，四个音放一起
像四个人在说话。这里全部用正弦叠加 + 指数包络现算：音色同源，只差音符
与包络，听感上就像同一台机器在报告不同的事——这正是"音效语言"要的效果，
也顺手省掉了素材授权与体积问题。

## 四个音的语义

| 事件     | 听感              | 什么时候响                                   |
|----------|-------------------|----------------------------------------------|
| `tap`    | 一声轻"嗒"        | agent 从空闲/等你 → 开工（默认关）            |
| `chime`  | 三音上行"叮-咚-咣"| 干完一件活                                    |
| `chord`  | 四音齐鸣          | 同一批里好几个一起干完（不给每个都放一遍）    |
| `knocks` | 两声"咚·咚"       | 干完了 40 秒还没人理，且窗口不在前台          |

## 音高为什么这么选

- 完成是**上行且收在高音**（G6→C7→E7），属"解决"，听着是句号。
- 催促是**同音重复**（A5 敲两下），没有旋律走向，听着是"喂"，不是句号——
  它必须和完成音一耳朵分开，否则用户以为又完成了一个。
- 开工是一声**孤立的 D6**，短、轻、不带尾音，像开关按下的那一下。

## 响度

峰值按事件分级：开工 0.20、完成 0.40、催促 0.47、齐鸣 0.44（满幅 = 1.0）。
催促最响是故意的——它是唯一一个"需要你动手"的声音。整体再乘音量档。

## 缓存

首次播放时合成到 `data/sounds/<event>_<volume>.wav`，之后直接复用。
文件名带音量档，改档不用重新算，也不会互相覆盖。
"""

from __future__ import annotations

import math
import random
import struct
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Tuple

SAMPLE_RATE = 44100
SOUND_SUBDIR = "sounds"
EVENTS = ("tap", "chime", "chord", "knocks")

# 音量档 → 整体倍数。winsound 没有音量参数，只能在合成时把波形缩掉。
VOLUMES: Dict[str, float] = {"soft": 0.62, "normal": 1.0}

# 各事件的峰值上限（乘音量档之前）。催促最响：它是唯一需要用户动手的。
PEAKS: Dict[str, float] = {"tap": 0.20, "chime": 0.40, "chord": 0.44, "knocks": 0.47}


@dataclass(frozen=True)
class Note:
    """一个音符：什么时候进、多长、多高、多响、衰减多快、多亮、多少敲击噪声。"""

    at: float
    dur: float
    freq: float
    amp: float = 1.0
    decay: float = 9.0
    bright: float = 0.18
    wood: float = 0.0


# 音高取自十二平均律（A4=440）：D6 1174.66 / A5 880 / G6 1567.98 / C7 2093 / E7 2637.02
SCORES: Dict[str, List[Note]] = {
    # 开工：一声孤立的"嗒"，短到不会打断任何事
    "tap": [
        Note(0.00, 0.16, 1174.66, amp=0.90, decay=24.0, bright=0.10),
    ],
    # 完成：上行三音，末音长尾，落在 E7
    "chime": [
        Note(0.000, 0.14, 1567.98, amp=0.85, decay=15.0, bright=0.22),
        Note(0.085, 0.14, 2093.00, amp=0.85, decay=14.0, bright=0.24),
        Note(0.170, 0.34, 2637.02, amp=1.00, decay=6.5, bright=0.26),
    ],
    # 齐鸣：四个音同时进，尾音更宽——"不止一个"
    "chord": [
        Note(0.000, 0.55, 1046.50, amp=0.70, decay=5.2, bright=0.12),
        Note(0.010, 0.55, 2093.00, amp=0.80, decay=4.8, bright=0.20),
        Note(0.035, 0.52, 2637.02, amp=0.70, decay=4.4, bright=0.22),
        Note(0.060, 0.48, 3136.00, amp=0.55, decay=4.0, bright=0.18),
    ],
    # 催促：同音敲两下，带木质起音（短噪声），刻意不构成旋律
    "knocks": [
        Note(0.000, 0.12, 880.00, amp=1.00, decay=26.0, bright=0.30, wood=0.55),
        Note(0.145, 0.12, 880.00, amp=1.00, decay=26.0, bright=0.30, wood=0.55),
    ],
}


def _render(notes: List[Note], peak: float, volume: float) -> List[float]:
    """把音符表叠成一条单声道浮点波形。"""
    total = max(note.at + note.dur for note in notes) + 0.04
    count = int(SAMPLE_RATE * total)
    buffer = [0.0] * count
    rng = random.Random(17)  # 固定种子：噪声可复现，测试结果才稳定
    attack = max(1, int(0.003 * SAMPLE_RATE))  # 3ms 淡入，消除起音爆音

    for note in notes:
        start = int(note.at * SAMPLE_RATE)
        length = int(note.dur * SAMPLE_RATE)
        omega = 2.0 * math.pi * note.freq
        for i in range(length):
            index = start + i
            if index >= count:
                break
            t = i / SAMPLE_RATE
            envelope = math.exp(-note.decay * t)
            if i < attack:
                envelope *= i / attack
            value = math.sin(omega * t)
            if note.bright:
                value += note.bright * math.sin(2.0 * omega * t) * 0.5
            if note.wood:
                # 敲击噪声只活 8ms：够"硬"，又不会变成沙沙的底噪
                value += note.wood * rng.uniform(-1.0, 1.0) * math.exp(-t * 120.0)
            buffer[index] += note.amp * envelope * value

    loudest = max(1e-9, max(abs(sample) for sample in buffer))
    scale = (peak * volume) / loudest
    return [sample * scale for sample in buffer]


def _encode(samples: List[float]) -> bytes:
    frames = bytearray()
    for sample in samples:
        clipped = max(-1.0, min(1.0, sample))
        frames += struct.pack("<h", int(clipped * 32767))
    return bytes(frames)


def wav_path(data_dir: Path, event: str, volume: str = "normal") -> Path:
    return data_dir / SOUND_SUBDIR / f"{event}_{volume}.wav"


def write_wav(path: Path, event: str, volume: str = "normal") -> None:
    if event not in SCORES:
        raise ValueError(f"未知音效事件：{event}")
    volume = volume if volume in VOLUMES else "normal"
    samples = _render(SCORES[event], PEAKS[event], VOLUMES[volume])
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(_encode(samples))


def ensure_all(data_dir: Path, volume: str = "normal") -> Dict[str, Path]:
    """确保当前音量档的四个音都在磁盘上，返回 event → 路径。"""
    volume = volume if volume in VOLUMES else "normal"
    result: Dict[str, Path] = {}
    for event in EVENTS:
        path = wav_path(data_dir, event, volume)
        if not path.exists():
            write_wav(path, event, volume)
        result[event] = path
    return result


def duration_of(event: str) -> float:
    notes = SCORES.get(event, [])
    if not notes:
        return 0.0
    return max(note.at + note.dur for note in notes)


def describe(event: str) -> str:
    """给设置页用的一句话说明。"""
    return {
        "tap": "开工：一声轻响",
        "chime": "完成：三音上行",
        "chord": "多个同时完成：四音齐鸣",
        "knocks": "催促：四十秒没人理，敲两下",
    }.get(event, event)
