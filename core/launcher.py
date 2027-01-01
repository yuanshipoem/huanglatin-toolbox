"""工具启动与系统图标提取。

这里刻意与界面解耦：界面只管展示，真正的“启动 / 定位文件 / 取图标”
都收敛在这里，方便以后替换实现。
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QFileInfo, QRect
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import QFileIconProvider

from .models import Tool

# 双击/拖进来时可以接受的程序形态：快捷方式、批处理、网址、目录都算。
# Word 文档也按工具管理：由系统默认程序（Word / WPS）打开，方便集中放写作材料。
DOCUMENT_SUFFIXES = (
    ".doc",
    ".docx",
    ".docm",
    ".dot",
    ".dotx",
    ".rtf",
    ".odt",
    ".wps",
)
LAUNCHABLE_SUFFIXES = (
    ".exe",
    ".lnk",
    ".bat",
    ".cmd",
    ".ps1",
    ".url",
    ".msi",
    *DOCUMENT_SUFFIXES,
)
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
FILE_DIALOG_FILTER = (
    "程序、文档与脚本 (*.exe *.lnk *.bat *.cmd *.ps1 *.url *.msi "
    "*.doc *.docx *.docm *.dot *.dotx *.rtf *.odt *.wps);;所有文件 (*.*)"
)


def is_launchable(path: str | Path) -> bool:
    target = Path(path)
    return target.is_dir() or target.suffix.lower() in LAUNCHABLE_SUFFIXES


def resolve_launch_path(path: str | Path | None) -> str:
    """把快捷方式解析成它指向的真实程序；解析失败时原样返回。

    只处理 .lnk：导入/编辑工具时调用它，卡片和启动器就能直接绑定到
    真实的 exe，而不是停在快捷方式外壳上。
    """
    if not path:
        return ""
    source = Path(path)
    if source.suffix.lower() == ".lnk" and source.exists():
        resolved = QFileInfo(str(source)).symLinkTarget()
        if resolved and Path(resolved).exists():
            return str(Path(resolved))
    return str(source)


def _trimmed_icon(icon: QIcon) -> QIcon:
    """裁掉图标四周的透明留白，避免小图标在 52px 卡片里显得过小。"""
    if icon.isNull():
        return QIcon()
    pixmap = icon.pixmap(256, 256)
    if pixmap.isNull():
        return icon
    image = pixmap.toImage().convertToFormat(QImage.Format_ARGB32)
    width, height = image.width(), image.height()
    if width <= 0 or height <= 0:
        return icon
    left, top, right, bottom = width, height, -1, -1
    # ARGB32 每像素 4 字节，alpha 在最高字节；直接扫字节比逐像素构造 QColor 快很多。
    bits = image.constBits()
    stride = image.bytesPerLine()
    for y in range(height):
        row = y * stride
        for x in range(width):
            if bits[row + x * 4 + 3] > 16:
                if x < left:
                    left = x
                if x > right:
                    right = x
                if y < top:
                    top = y
                if y > bottom:
                    bottom = y
    if right < left or bottom < top:
        return icon
    if left == 0 and top == 0 and right == width - 1 and bottom == height - 1:
        return icon
    pad = max(1, int(max(width, height) * 0.02))
    rect = QRect(
        max(0, left - pad),
        max(0, top - pad),
        min(width, right + 1 + pad) - max(0, left - pad),
        min(height, bottom + 1 + pad) - max(0, top - pad),
    )
    cropped = image.copy(rect)
    if cropped.isNull():
        return icon
    return QIcon(QPixmap.fromImage(cropped))


def icon_for_path(path: str | None) -> QIcon:
    """提取文件在系统资源管理器中的图标。

    Windows 快捷方式（.lnk）交给 QFileIconProvider 时，Qt 往往只拿到
    32px 级的小图，放到 52px 卡片上会明显发糊；先解析快捷方式目标，
    再从真实 exe/文件取图标，就能拿到 256px 的高清图标。
    部分程序（如 CZUR）导出的图标带大块透明留白，这里顺便裁掉。
    """
    if not path or not Path(path).exists():
        return QIcon()
    source = Path(resolve_launch_path(path))
    provider = QFileIconProvider()
    icon = provider.icon(QFileInfo(str(source)))
    return _trimmed_icon(icon) if not icon.isNull() else QIcon()


def _open_with_shell(program: Path) -> tuple[bool, str, int]:
    """用 ShellExecute 打开快捷方式、网址、文档或目录，交给系统默认程序。"""
    if sys.platform != "win32":
        return False, "当前系统不支持直接打开该类型", 0
    try:
        os.startfile(str(program))  # type: ignore[attr-defined]
        return True, "已打开", 0
    except OSError as exc:
        return False, f"打开失败：{exc.strerror or exc}", 0


def _run_script(program: Path, args: list[str]) -> tuple[bool, str, int]:
    """批处理/命令脚本需要借助 cmd.exe；脱离控制台启动，避免闪一下就关。"""
    comspec = os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe")
    command = [comspec, "/c", str(program), *args]
    try:
        proc = subprocess.Popen(
            command,
            cwd=str(program.parent),
            creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
            close_fds=True,
        )
        return True, "已启动", int(proc.pid)
    except OSError as exc:
        return False, f"启动失败：{exc.strerror or exc}", 0


def launch_tool(tool: Tool) -> tuple[bool, str, int]:
    """启动工具，返回 (是否成功, 提示信息, 进程号)。

    进程号用于使用记录统计这次使用的时长；取不到时为 0。
    """
    if getattr(tool, "needs_confirmation", False):
        return False, f"「{tool.name}」来自导入的清单，请先在主界面确认后再启动", 0
    if not tool.path:
        return False, "该工具尚未绑定程序，双击卡片即可选择可执行文件", 0
    program = Path(resolve_launch_path(tool.path))
    if not program.exists():
        return False, f"找不到程序：{program}", 0

    args = shlex.split(tool.args, posix=False) if tool.args else []
    args = [arg.strip('"') for arg in args]

    if program.is_dir():
        ok, message, _pid = _open_with_shell(program)
        return (True, f"已打开 {tool.name}", 0) if ok else (False, message, 0)

    suffix = program.suffix.lower()
    if suffix in {".lnk", ".url", ".msi"}:
        ok, message, _pid = _open_with_shell(program)
        return (True, f"已启动 {tool.name}", 0) if ok else (False, message, 0)

    if suffix in DOCUMENT_SUFFIXES:
        # Word 文档等交给系统默认程序（Word / WPS），不走 QProcess。
        ok, message, _pid = _open_with_shell(program)
        return (True, f"已打开 {tool.name}", 0) if ok else (False, message, 0)

    if suffix in {".bat", ".cmd"}:
        ok, message, pid = _run_script(program, args)
        return (True, f"已启动 {tool.name}", pid) if ok else (False, message, 0)

    if suffix in {".ps1"}:
        command = [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(program),
            *args,
        ]
        try:
            proc = subprocess.Popen(
                command,
                cwd=str(program.parent),
                creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
                close_fds=True,
            )
            return True, f"已启动 {tool.name}", int(proc.pid)
        except OSError as exc:
            return False, f"启动失败：{exc.strerror or exc}", 0

    from PySide6.QtCore import QProcess

    ok, pid = QProcess.startDetached(str(program), args, str(program.parent))
    if not ok:
        return False, f"启动失败：{program.name}", 0
    return True, f"已启动 {tool.name}", int(pid or 0)


def reveal_in_explorer(path: str | None) -> tuple[bool, str]:
    """在文件管理器中定位文件。"""
    if not path or not Path(path).exists():
        return False, "文件不存在，无法定位"
    try:
        subprocess.Popen(["explorer", "/select,", str(Path(path).resolve())])
        return True, "已在文件管理器中定位"
    except OSError as exc:
        return False, f"定位失败：{exc}"


def find_replacement(tool: Tool) -> str | None:
    """为失效路径找一个替代：只在 PATH 中按同名程序探查，找不到就返回 None。

    这是「尽力而为」的自动修复——不递归搜索磁盘（太慢），只处理
    python / ffmpeg 这类已加入 PATH 的命令行工具。
    """
    if not tool.path:
        return None
    name = Path(tool.path).name
    stem = Path(tool.path).stem
    for candidate in (name, stem):
        found = shutil.which(candidate)
        if found and Path(found).exists():
            return str(Path(found))
    return None


def pretty_path(path: str | None) -> str:
    """把路径压缩成适合卡片显示的简短形式。"""
    if not path:
        return "未绑定程序"
    name = Path(path).name
    return name if len(name) <= 28 else name[:25] + "..."
