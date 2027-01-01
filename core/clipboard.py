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
- 图片剪贴板默认关闭；开启后单张图片受大小上限限制，超过上限直接跳过，
  图片本体单独存到 `data/clipboard_images/`，历史 JSON 只记文件名和尺寸；
- 单条可快捷删除，删除时连图片文件和 .bak/.tmp 一起清掉；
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

# 图片剪贴板默认关闭；开启后单张默认 2MB，可选档位见 IMAGE_MAX_CHOICES_KB。
IMAGE_SUBDIR = "clipboard_images"
DEFAULT_IMAGE_MAX_KB = 2048
MIN_IMAGE_MAX_KB = 512
MAX_IMAGE_MAX_KB = 16384
IMAGE_MAX_CHOICES_KB = (512, 1024, 2048, 4096)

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


def clamp_image_max_kb(value: Any) -> int:
    """把图片上限夹到允许区间，避免设置里写入离谱的值。"""
    try:
        kb = int(value)
    except (TypeError, ValueError):
        kb = DEFAULT_IMAGE_MAX_KB
    return max(MIN_IMAGE_MAX_KB, min(MAX_IMAGE_MAX_KB, kb))


def is_image_item(item: Dict[str, Any]) -> bool:
    return item.get("kind") == "image" or bool(item.get("image"))


def _item_bytes(item: Dict[str, Any]) -> int:
    text = str(item.get("text") or "").encode("utf-8", "ignore")
    html = str(item.get("html") or "").encode("utf-8", "ignore")
    image_bytes = int(item.get("bytes") or 0) if is_image_item(item) else 0
    return len(text) + len(html) + max(0, image_bytes)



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
        images_enabled: bool = False,
        image_max_kb: int = DEFAULT_IMAGE_MAX_KB,
    ):
        super().__init__()
        self.path = Path(path)
        self.max_items = max_items
        self.exclude_apps: List[str] = [
            s.lower() for s in (exclude_apps if exclude_apps is not None else DEFAULT_EXCLUDE_APPS)
        ]
        self.images_enabled = bool(images_enabled)
        self.image_max_kb = clamp_image_max_kb(image_max_kb)
        self._image_dir = self.path.parent / IMAGE_SUBDIR
        self.items: List[Dict[str, Any]] = []
        self.warnings: List[str] = []
        self.last_skip_reason: Optional[str] = None
        self._last_sig: Optional[str] = None
        # 被排除来源复制过的内容，指纹只留在内存里。用户随后唤出粘贴面板时，
        # 前台窗口变成工具箱自身；没有这个拦截，同一段内容会被当成新复制再记一次。
        self._blocked_sig: Optional[str] = None
        self._dirty = False
        self._bytes = 0
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_DELAY_MS)
        self._save_timer.timeout.connect(self.save)
        self._load()
        # 旧版本可能已经在 .bak/.tmp 里留下明文历史；启动时即清掉，
        # 不等下一次记录或手动清空。
        self._purge_plaintext_backups()
        # 载入时如果裁掉了过期/超限条目，尽快落盘一次，别让旧内容继续躺在文件里。
        if self._dirty and QApplication.instance() is not None:
            self._save_timer.start(0)

    # ---------- 图片路径 ----------

    def _image_path(self, filename: str) -> Optional[Path]:
        """把历史里记录的文件名解析成本机图片路径，并挡住目录穿越。"""
        name = str(filename or "").strip()
        if not name or Path(name).name != name:
            return None
        return self._image_dir / name

    def image_path(self, item: Dict[str, Any]) -> Optional[Path]:
        """面板取缩略图用：只认本机 clipboard_images 下的文件。"""
        if not is_image_item(item):
            return None
        path = self._image_path(str(item.get("image") or ""))
        if path is None or not path.is_file():
            return None
        return path

    def _delete_image(self, item: Dict[str, Any]) -> None:
        if not is_image_item(item):
            return
        path = self._image_path(str(item.get("image") or ""))
        if path is None:
            return
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    def _clear_image_files(self) -> None:
        try:
            if not self._image_dir.is_dir():
                return
            for child in self._image_dir.iterdir():
                if child.is_file():
                    child.unlink(missing_ok=True)
            self._image_dir.rmdir()
        except OSError:
            pass

    @staticmethod
    def _image_to_png(image: Any) -> Optional[tuple[bytes, int, int]]:
        """QImage / QPixmap 转成 PNG 字节，顺便给出宽高。失败返回 None。"""
        try:
            from PySide6.QtCore import QBuffer, QIODevice
            from PySide6.QtGui import QImage, QPixmap

            if isinstance(image, QPixmap):
                image = image.toImage()
            if not isinstance(image, QImage) or image.isNull():
                return None
            buf = QBuffer()
            if not buf.open(QIODevice.WriteOnly):
                return None
            if not image.save(buf, "PNG"):
                return None
            data = bytes(buf.data())
            if not data:
                return None
            return data, image.width(), image.height()
        except Exception:
            return None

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
            pinned = bool(entry.get("pinned"))
            stamp = entry.get("ts")
            # 置顶条目是用户明确留下的，不随 30 天过期流掉。
            if not pinned and isinstance(stamp, (int, float)) and stamp < cutoff:
                changed = True
                continue

            if is_image_item(entry):
                filename = str(entry.get("image") or "").strip()
                image_path = self._image_path(filename)
                if image_path is None or not image_path.is_file():
                    changed = True
                    continue
                try:
                    size_bytes = image_path.stat().st_size
                except OSError:
                    changed = True
                    continue
                sig = str(entry.get("sig") or "")
                if not sig:
                    try:
                        sig = hashlib.sha1(image_path.read_bytes()).hexdigest()
                    except OSError:
                        changed = True
                        continue
                items.append(
                    {
                        "sig": sig,
                        "kind": "image",
                        "text": "",
                        "html": "",
                        "image": filename,
                        "width": int(entry.get("width") or 0),
                        "height": int(entry.get("height") or 0),
                        "bytes": size_bytes,
                        "source": str(entry.get("source") or "")[:60],
                        "ts": float(stamp) if isinstance(stamp, (int, float)) else time.time(),
                        "truncated": False,
                        "pinned": pinned,
                    }
                )
                continue

            text = str(entry.get("text") or "").strip()
            if not text:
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
            # 剪贴板历史不生成上一版 .bak：过期与自动淘汰删掉的条目，
            # 不应在备份里继续活着。
            atomic_write_json(self.path, payload, keep_backup=False)
            self._dirty = False
            self._purge_plaintext_backups()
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
        source = _current_foreground_app()
        text = mime.text() if mime.hasText() else ""
        if (text or "").strip():
            html = mime.html() if mime.hasHtml() else ""
            before = len(self.items)
            self.record(text, html, source)
            return len(self.items) != before
        # 没有文本时才看图片：图片剪贴板默认关闭，开启后才处理。
        if self.images_enabled and mime.hasImage():
            converted = self._image_to_png(mime.imageData())
            if converted is None:
                return False
            data, width, height = converted
            return self.record_image(data, width, height, source)
        return False

    def record(self, text: str, html: Optional[str], source: str) -> None:
        """把一次剪贴板变化记进历史；空文本、被排除的来源直接忽略。"""
        text = (text or "").strip()
        if not text:
            return
        # 去重指纹按原始文本算，避免两条只在 64KB 之后不同的长文被误判成同一条。
        sig = self._signature(text)
        # 来源未知时按敏感内容处理：读不到前台窗口时宁可漏记普通文本，
        # 也不能把密码管理器里的内容当成“来源空白”写进历史。
        excluded = (not source) or any(k in source.lower() for k in self.exclude_apps)
        if excluded or sig == self._blocked_sig:
            self._blocked_sig = sig
            return
        # 出现了别的新内容，之前拒绝过的指纹不再需要拦。
        self._blocked_sig = None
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

    def record_image(self, data: bytes, width: int, height: int, source: str) -> bool:
        """记录一张剪贴板图片。图片剪贴板关闭、超大或被排除来源时直接跳过。"""
        self.last_skip_reason = None
        if not self.images_enabled:
            self.last_skip_reason = "图片剪贴板未开启"
            return False
        raw = bytes(data or b"")
        if not raw:
            return False
        if len(raw) > self.image_max_kb * 1024:
            self.last_skip_reason = f"图片超过 {self.image_max_kb} KB 上限"
            return False
        source = (source or "")[:60]
        sig = hashlib.sha1(raw).hexdigest()
        excluded = (not source) or any(k in source.lower() for k in self.exclude_apps)
        if excluded or sig == self._blocked_sig:
            self._blocked_sig = sig
            self.last_skip_reason = "来源在排除列表"
            return False
        self._blocked_sig = None
        if sig == self._last_sig:
            return False
        self._last_sig = sig

        filename = f"{sig}.png"
        try:
            self._image_dir.mkdir(parents=True, exist_ok=True)
            tmp = self._image_dir / (filename + ".tmp")
            tmp.write_bytes(raw)
            tmp.replace(self._image_dir / filename)
        except OSError:
            self._warn("剪贴板图片写入失败，本次记录没有保存")
            return False

        now = time.time()
        self._prune_expired(now)
        item: Dict[str, Any] = {
            "sig": sig,
            "kind": "image",
            "text": "",
            "html": "",
            "image": filename,
            "width": int(width or 0),
            "height": int(height or 0),
            "bytes": len(raw),
            "source": source,
            "ts": now,
            "truncated": False,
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
        self._schedule_save()
        return True

    def remove(self, index: int) -> bool:
        """删除第 index 条；置顶/普通都行，图片文件与旧明文备份一起清掉。"""
        if index < 0 or index >= len(self.items):
            return False
        item = self.items.pop(index)
        self._bytes = max(0, self._bytes - _item_bytes(item))
        self._delete_image(item)
        self._dirty = True
        self.flush()
        self._purge_plaintext_backups()
        return True

    def _purge_plaintext_backups(self) -> None:
        """清掉 .bak/.tmp：它们是上一版历史明文，删除记录后不该继续留着。"""
        for suffix in (".bak", ".tmp"):
            sibling = self.path.with_name(self.path.name + suffix)
            try:
                sibling.unlink(missing_ok=True)
            except OSError:
                self._warn(f"未能删除 {sibling.name}")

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
                self._delete_image(item)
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
            self._delete_image(dropped)
            removed = True
        while self._bytes > MAX_TOTAL_BYTES and len(self.items) > 1:
            idx = self._evict_index()
            if idx is None:
                break
            dropped = self.items.pop(idx)
            self._bytes -= _item_bytes(dropped)
            self._delete_image(dropped)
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

    def set_images(self, enabled: bool, max_kb: Optional[int] = None) -> None:
        """图片剪贴板总开关与单张上限；只影响之后的记录，已有图片保留。"""
        self.images_enabled = bool(enabled)
        if max_kb is not None:
            self.image_max_kb = clamp_image_max_kb(max_kb)

    def clear(self) -> None:
        for item in self.items:
            self._delete_image(item)
        self._clear_image_files()
        self.items = []
        self._last_sig = None
        self._blocked_sig = None
        self._bytes = 0
        self._dirty = True
        self.flush()
        # 原子写会把清空前的历史备份到 .bak；对剪贴板来说那是第二份明文。
        # 清空必须连 .bak/.tmp 一起删掉，否则「退出时清空」只是藏起了主文件。
        self._purge_plaintext_backups()

    # ---------- 写回 ----------

    def copy_sensitive(self, text: str) -> bool:
        """临时写回验证码等敏感文本：不记历史、不落盘，也不改动待保存内容。

        提前把指纹记为“刚由本程序写回”，让 ClipboardWatcher / poll_current
        即使同步收到系统回调也不会把它当作用户新复制的内容。
        """
        text = (text or "").strip()
        if not text:
            return False
        app = QApplication.instance()
        if app is None:
            return False
        self._last_sig = self._signature(text)
        self._blocked_sig = None
        app.clipboard().setText(text)
        return True

    def restore(self, index: int) -> bool:
        """把第 index 条写回系统剪贴板（文本保持原格式，图片按 PNG 放回）。"""
        if index < 0 or index >= len(self.items):
            return False
        item = self.items[index]
        app = QApplication.instance()
        if app is None:
            return False
        clip = app.clipboard()
        # 写回后 dataChanged 会触发轮询：先认下这条的指纹，避免立刻重复记录。
        if item.get("sig"):
            self._last_sig = str(item["sig"])

        if is_image_item(item):
            path = self.image_path(item)
            if path is None:
                return False
            try:
                from PySide6.QtCore import QMimeData
                from PySide6.QtGui import QImage

                image = QImage(str(path))
                if image.isNull():
                    return False
                mime = QMimeData()
                mime.setImageData(image)
                clip.setMimeData(mime)
                return True
            except Exception:
                return False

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
