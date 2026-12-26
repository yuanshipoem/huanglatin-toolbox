"""全局快捷键字符串解析（不依赖 Qt / Win32）。"""

from __future__ import annotations

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008


def parse_hotkey(spec: str, *, default_vk: int = 0xC0) -> tuple[int, int]:
    """解析 ctrl/alt/shift/win + 单键；未知键与纯单键回退为安全的 Alt 组合。"""
    mods = 0
    vk = default_vk
    for raw in str(spec or "").split("+"):
        tok = raw.strip().lower()
        if tok in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif tok == "alt":
            mods |= MOD_ALT
        elif tok == "shift":
            mods |= MOD_SHIFT
        elif tok in ("win", "meta", "cmd"):
            mods |= MOD_WIN
        elif tok == "`" or tok == "~":
            vk = 0xC0
        elif tok == "space":
            vk = 0x20
        elif len(tok) == 1 and "a" <= tok <= "z":
            vk = ord(tok.upper())
        elif len(tok) == 1 and "0" <= tok <= "9":
            vk = ord(tok)
        elif len(tok) in (2, 3) and tok.startswith("f") and tok[1:].isdigit():
            number = int(tok[1:])
            if 1 <= number <= 12:
                vk = 0x70 + number - 1
    if mods == 0:
        mods = MOD_ALT
    return mods, vk


def human_hotkey(spec: str) -> str:
    labels = {"ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win", "meta": "Win", "cmd": "Win", "space": "Space"}
    raw = [p.strip() for p in str(spec or "").split("+") if p.strip()]
    return "+".join(labels.get(p.lower(), p.upper() if len(p) == 1 else p.title()) for p in raw) or "Ctrl+Alt+C"
