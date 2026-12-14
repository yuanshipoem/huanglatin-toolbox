"""剪贴板历史：监听系统剪贴板，记录文本 + 富文本，本地持久化。

设计定位：
粘贴管理器是「按需唤出、用完即走」的瞬时浮层，与桌面悬浮球完全解耦——
悬浮球继续只做 agent 监视，这里独立监听、独立存盘、独立唤出。

三条纪律：
- 只碰 `QClipboard` 的 dataChanged，不做轮询；去重、写盘都尽量轻，不卡 UI；
- 记录内容默认「文本 + 富文本」（html），粘贴回剪贴板时保留原格式，纯文本处自动降级；
- 数据只落在本机 `data/clipboard_history.json`，复用 storage 的原子写，坏文件不闪退。

安全阀（都由设置控制，默认偏保守）：
- 条数上限（默认 100）之外，再加字节预算：单条文本 64KB、富文本 256KB、全库 24MB，
  防止一次大段复制把历史撑成几十 MB；
- 连续相同内容不重复记录；
- 按来源应用排除（默认已排除密码管理器 / 银行等敏感窗口的关键词）；
- 30 天自动过期（置顶条目不受过期与自动淘汰影响）；
- 任意条目可置顶，置顶区始终排在列表最前，置顶状态随历史持久化；
- 写盘延迟 2 秒合并，退出时 flush，不再每复制一次就同步重写整个文件；
- 一键清空，可选「退出时清空」。
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QClipboard
from PySide6.QtWidgets import QApplication

from .storage import atomic_write_json, read_json_object


# 状态文件里的顶层键；其余旧字段迁移时丢弃
_HISTORY_KEYS = ("version", "items")

# 单条与全库的体积上限：64KB 文本足够容纳一篇长文，同时防止截图/网页整页塞爆。
MAX_TEXT_BYTES = 64 * 1024
MAX_HTML_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 24 * 1024 * 1024

# 历史保留天数；超期条目在载入和每次记录时清掉。
HISTORY_TTL_DAYS = 30

# 复制后 2 秒合并写一次盘；退出时强制 flush。
SAVE_DELAY_MS = 2000

# 默认排除：来源窗口标题命中即不记录。覆盖主流密码管理器、银行、支付页面。
DEFAULT_EXCLUDE_TEXT = (
    "1password, bitwarden, keepass, lastpass, enpass, "
    "密码, 银行, 支付宝, 微信支付, bank, password"
)
DEFAULT_EXCLUDE_APPS = tuple(
    part.strip().lower() for part in DEFAULT_EXCLUDE_TEXT.split(",") if part.strip()
)


def _truncate_bytes(text: str, limit: int) -> tuple[str, bool]:
    """按 UTF-8 字节数截断，避免把多字节字符切成乱码。"""
    raw = text.encode("utf-8", "ignore")
    if len(raw) <= limit:
        return text, False
    return raw[:limit].decode("utf-8", "ignore"), True


def _item_bytes(item: Dict[str, Any]) -> int:
    text = str(item.get("text") or "").encode("utf-8", "ignore")
    html = str(item.get("html") or "").encode("utf-8", "ignore")
    return len(text) + len(html)



def _current_foreground_app() -> str:
    """识别当前前台窗口标题，用作粘贴内容的「来源应用」。

    用 user32 拿前台窗口（GetForegroundWindow + GetWindowTextW），
    拿不到就返回空串。与 ui/window_snap.py 的枚举不同，这里只关心前台那一个。
    """
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.strip()
        # 标题太长没意义，截到 60 字符足够辨认是哪个软件
        return title[:60]
    except Exception:
        return ""


class ClipboardStore(QObject):
    """剪贴板历史的监听与持久化。

    挂在主窗口里、和 QClipboard 的 dataChanged 信号直连；不自己开线程，
    记录动作很轻（算个 hash + 追加到内存列表 + 节流写盘），不会卡住 UI。
    """

    MAX_ITEMS = 100  # 默认上限，可被设置覆盖

    def __init__(
        self,
        path: str | Path,
        max_items: int = MAX_ITEMS,
        exclude_apps: Optional[List[str]] = None,
    ):
        super().__init__()
        self.path = Path(path)
        self.max_items = max_items
        self.exclude_apps: List[str] = [
            s.lower() for s in (exclude_apps if exclude_apps is not None else DEFAULT_EXCLUDE_APPS)
        ]
        self.items: List[Dict[str, Any]] = []
        self.warnings: List[str] = []
        self._last_sig: Optional[str] = None
        self._dirty = False
        self._bytes = 0
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_DELAY_MS)
        self._save_timer.timeout.connect(self.save)
        self._load()
        # 载入时如果裁掉了过期/超限条目，尽快落盘一次，别让旧内容继续躺在文件里。
        if self._dirty and QApplication.instance() is not None:
            self._save_timer.start(0)

    # ---------- 读写 ----------

    def _load(self) -> None:
        payload, reason = read_json_object(self.path)
        if payload is None:
            if self.path.exists() and reason:
                self._warn(reason)
            return
        raw = payload.get("items")
        if not isinstance(raw, list):
            return

        cutoff = time.time() - HISTORY_TTL_DAYS * 86400
        items: List[Dict[str, Any]] = []
        changed = False
        for entry in raw:
            if not isinstance(entry, dict):
                changed = True
                continue
            text = str(entry.get("text") or "").strip()
            if not text:
                changed = True
                continue
            pinned = bool(entry.get("pinned"))
            stamp = entry.get("ts")
            # 置顶条目是用户明确留下的，不随 30 天过期流掉。
            if not pinned and isinstance(stamp, (int, float)) and stamp < cutoff:
                changed = True
                continue

            html = str(entry.get("html") or "")
            text, text_cut = _truncate_bytes(text, MAX_TEXT_BYTES)
            html_cut = False
            if html:
                html, html_cut = _truncate_bytes(html, MAX_HTML_BYTES)
            # HTML 被截断后标签会坏掉，宁可不留富文本，也不要粘贴出半张网页。
            if html_cut:
                html = ""
            if text_cut or html_cut:
                changed = True

            items.append(
                {
                    "sig": entry.get("sig") or self._signature(text),
                    "text": text,
                    "html": html,
                    "source": str(entry.get("source") or "")[:60],
                    "ts": float(stamp) if isinstance(stamp, (int, float)) else time.time(),
                    "truncated": bool(entry.get("truncated")) or text_cut or html_cut,
                    "pinned": pinned,
                }
            )

        # 置顶区在前、普通区按原顺序在后；稳定排序保证同区内的时间顺序不变。
        if any(it.get("pinned") for it in items):
            ordered = [it for it in items if it.get("pinned")] + [
                it for it in items if not it.get("pinned")
            ]
            if ordered != items:
                items = ordered
                changed = True

        self.items = items
        self._bytes = sum(_item_bytes(it) for it in items)
        before_limit = len(self.items)
        self._apply_limits()
        if len(self.items) != before_limit:
            changed = True
        unpinned = next((it for it in self.items if not it.get("pinned")), None)
        self._last_sig = (unpinned or (self.items[0] if self.items else {})).get("sig")
        if changed:
            self._dirty = True

    def _warn(self, message: str) -> None:
        """去重后保留最近几条警告，避免每次写盘失败都往列表里塞重复文本。"""
        if message not in self.warnings:
            self.warnings.append(message)
        del self.warnings[:-4]

    def save(self) -> None:
        """把内存历史写盘；没有改动时直接跳过。"""
        if not self._dirty:
            return
        payload = {"version": 1, "items": self.items}
        try:
            atomic_write_json(self.path, payload)
            self._dirty = False
        except OSError:
            self._warn("剪贴板历史写入失败，本次记录可能没有保存")

    def flush(self) -> None:
        """立即落盘（退出/清空/改上限时调用）。"""
        if self._save_timer.isActive():
            self._save_timer.stop()
        self.save()

    def _schedule_save(self) -> None:
        """2 秒合并写：连续复制时只写一次文件。"""
        self._save_timer.start()

    # ---------- 记录 ----------

    @staticmethod
    def _signature(text: str) -> str:
        """内容指纹：去掉空白差异后做 sha1，连续相同内容不算新记录。"""
        norm = " ".join(text.split())
        return hashlib.sha1(norm.encode("utf-8", "ignore")).hexdigest()

    def poll_current(self) -> bool:
        """主动读一次系统剪贴板并记入历史。

        Windows 下 QClipboard.dataChanged 跨进程复制时偶尔延迟或不发，
        导致刚复制的内容没进 store。面板唤出时调这个方法补一刀，
        保证「我刚复制的东西」一定出现在列表里。返回是否发生了记录。
        """
        app = QApplication.instance()
        if app is None:
            return False
        mime = app.clipboard().mimeData()
        if mime is None:
            return False
        text = mime.text() if mime.hasText() else ""
        if not (text or "").strip():
            return False
        html = mime.html() if mime.hasHtml() else ""
        before = len(self.items)
        self.record(text, html, _current_foreground_app())
        return len(self.items) != before

    def record(self, text: str, html: Optional[str], source: str) -> None:
        """把一次剪贴板变化记进历史；空文本、被排除的来源直接忽略。"""
        text = (text or "").strip()
        if not text:
            return
        if source and any(k in source.lower() for k in self.exclude_apps):
            return
        # 去重指纹按原始文本算，避免两条只在 64KB 之后不同的长文被误判成同一条。
        sig = self._signature(text)
        if sig == self._last_sig:
            return
        self._last_sig = sig

        text, text_cut = _truncate_bytes(text, MAX_TEXT_BYTES)
        html = html or ""
        html_cut = False
        if html:
            html, html_cut = _truncate_bytes(html, MAX_HTML_BYTES)
            if html_cut:
                html = ""
        truncated = text_cut or html_cut

        now = time.time()
        self._prune_expired(now)
        item: Dict[str, Any] = {
            "sig": sig,
            "text": text,
            "html": html,
            "source": (source or "")[:60],
            "ts": now,
            "truncated": truncated,
            "pinned": False,
        }
        # 新内容排在置顶区之后、普通区最前；置顶项不会被后来的复制顶下去。
        pos = 0
        while pos < len(self.items) and self.items[pos].get("pinned"):
            pos += 1
        self.items.insert(pos, item)
        self._bytes += _item_bytes(item)
        self._apply_limits()
        self._dirty = True
        # 2 秒合并写盘，别每次复制都同步重写整个 9MB 文件。
        self._schedule_save()

    def _prune_expired(self, now: float) -> None:
        cutoff = now - HISTORY_TTL_DAYS * 86400
        kept: List[Dict[str, Any]] = []
        removed = 0
        for item in self.items:
            if item.get("pinned"):
                kept.append(item)
                continue
            stamp = item.get("ts")
            if isinstance(stamp, (int, float)) and stamp < cutoff:
                self._bytes -= _item_bytes(item)
                removed += 1
                continue
            kept.append(item)
        if removed:
            self.items = kept
            self._dirty = True

    def _evict_index(self) -> Optional[int]:
        """挑一条可淘汰的条目：普通区最旧的；全是置顶时返回 None。"""
        for i in range(len(self.items) - 1, -1, -1):
            if not self.items[i].get("pinned"):
                return i
        return None

    def _apply_limits(self) -> None:
        """条数 + 全库字节双上限，从最旧的普通条目开始丢；置顶项不自动淘汰。"""
        removed = False
        while len(self.items) > self.max_items:
            idx = self._evict_index()
            if idx is None:
                break
            dropped = self.items.pop(idx)
            self._bytes -= _item_bytes(dropped)
            removed = True
        while self._bytes > MAX_TOTAL_BYTES and len(self.items) > 1:
            idx = self._evict_index()
            if idx is None:
                break
            dropped = self.items.pop(idx)
            self._bytes -= _item_bytes(dropped)
            removed = True
        self._bytes = max(0, self._bytes)
        if removed:
            self._dirty = True

    def pinned_count(self) -> int:
        return sum(1 for it in self.items if it.get("pinned"))

    def toggle_pin(self, index: int) -> bool:
        """切换第 index 条是否置顶；置顶区前置，普通区保持时间顺序。返回新状态。"""
        if index < 0 or index >= len(self.items):
            return False
        item = self.items.pop(index)
        pinned = not bool(item.get("pinned"))
        item["pinned"] = pinned
        if pinned:
            self.items.insert(0, item)
        else:
            pos = 0
            while pos < len(self.items) and self.items[pos].get("pinned"):
                pos += 1
            self.items.insert(pos, item)
        self._dirty = True
        self.flush()
        return pinned

    def set_max_items(self, n: int) -> None:
        n = max(5, min(int(n), 500))
        if n == self.max_items:
            return
        self.max_items = n
        self._apply_limits()
        self._dirty = True
        self.flush()

    def set_exclude_apps(self, apps: List[str]) -> None:
        self.exclude_apps = [s.lower() for s in (apps or [])]

    def clear(self) -> None:
        self.items = []
        self._last_sig = None
        self._bytes = 0
        self._dirty = True
        self.flush()
        # 原子写会把清空前的历史备份到 .bak；对剪贴板来说那是第二份明文。
        # 清空必须连 .bak/.tmp 一起删掉，否则「退出时清空」只是藏起了主文件。
        for suffix in (".bak", ".tmp"):
            sibling = self.path.with_name(self.path.name + suffix)
            try:
                sibling.unlink(missing_ok=True)
            except OSError:
                self._warn(f"未能删除 {sibling.name}")

    # ---------- 写回 ----------

    def restore(self, index: int) -> bool:
        """把第 index 条写回系统剪贴板（保持原格式）；失败返回 False。"""
        if index < 0 or index >= len(self.items):
            return False
        item = self.items[index]
        app = QApplication.instance()
        if app is None:
            return False
        clip = app.clipboard()
        text = item.get("text", "")
        html = item.get("html", "")
        if html:
            clip.setText(text)
            # 有富文本时把 html 一并放回，纯文本应用会自动取 text 分支
            try:
                from PySide6.QtCore import QMimeData

                mime = QMimeData()
                mime.setText(text)
                mime.setHtml(html)
                clip.setMimeData(mime)
            except Exception:
                clip.setText(text)
        else:
            clip.setText(text)
        return True


class ClipboardWatcher(QObject):
    """把 QClipboard.dataChanged 接到 ClipboardStore.record。

    之所以单独一层，是让「谁来监听说」和「记什么、怎么存」分开：
    QApplication 起来之后才 bind，store 本身不依赖事件循环。
    """

    def __init__(self, store: ClipboardStore):
        super().__init__()
        self.store = store
        self._bound = False

    def bind(self) -> None:
        if self._bound:
            return
        app = QApplication.instance()
        if app is None:
            return
        app.clipboard().dataChanged.connect(self._on_changed)
        self._bound = True

    def unbind(self) -> None:
        if not self._bound:
            return
        app = QApplication.instance()
        if app is not None:
            try:
                app.clipboard().dataChanged.disconnect(self._on_changed)
            except (TypeError, RuntimeError):
                pass
        self._bound = False

    def _on_changed(self) -> None:
        # 与面板唤出时的主动补读共用一条路径，避免「信号记一套、补读记一套」漂移
        self.store.poll_current()
