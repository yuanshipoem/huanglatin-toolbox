"""从 Windows 程序文件读取版本、产品名、发行商等详细信息。

导入工具时，这些信息本来就写在 exe 的版本资源里（资源管理器的“详细信息”
页签能看到），不需要用户手动抄一遍。读取失败时静默返回空信息，绝不影响导入。
"""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict

from .launcher import resolve_launch_path

# 这些名字通常是程序名/版本资源里的占位词，不如直接用文件名。
_GENERIC_NAMES = {"application", "app", "program", "main", "launcher", "setup", "installer"}
_OS_PRODUCT_HINTS = ("operating system", "操作系统")

_VERSION_FIELDS = (
    "ProductName",
    "FileDescription",
    "CompanyName",
    "ProductVersion",
    "FileVersion",
    "LegalCopyright",
    "Comments",
)


class _VsFixedFileInfo(ctypes.Structure):
    """VS_FIXEDFILEINFO 的二进制布局（只在 Windows 上被使用）。"""

    _fields_ = [
        ("dwSignature", ctypes.c_uint32),
        ("dwStrucVersion", ctypes.c_uint32),
        ("dwFileVersionMS", ctypes.c_uint32),
        ("dwFileVersionLS", ctypes.c_uint32),
        ("dwProductVersionMS", ctypes.c_uint32),
        ("dwProductVersionLS", ctypes.c_uint32),
        ("dwFileFlagsMask", ctypes.c_uint32),
        ("dwFileFlags", ctypes.c_uint32),
        ("dwFileOS", ctypes.c_uint32),
        ("dwFileType", ctypes.c_uint32),
        ("dwFileSubtype", ctypes.c_uint32),
        ("dwFileDateMS", ctypes.c_uint32),
        ("dwFileDateLS", ctypes.c_uint32),
    ]


def _clean(value: object) -> str:
    return str(value or "").strip().replace("\x00", "")


@dataclass(frozen=True)
class ProgramMetadata:
    """从程序版本资源中读到的字段；全部字段都可能为空。"""

    product_name: str = ""
    file_description: str = ""
    product_version: str = ""
    file_version: str = ""
    company: str = ""
    copyright: str = ""
    comments: str = ""

    def display_name(self, fallback: str) -> str:
        """优先使用对用户更友好的文件描述，其次产品名，最后文件名。"""
        for candidate in (self.file_description, self.product_name):
            name = _clean(candidate)
            if name and name.casefold() not in _GENERIC_NAMES:
                return name
        return fallback

    def description_for(self, name: str) -> str:
        """产品名与显示名不同时，可以作为一句话描述；否则退回发行商。"""
        product = _clean(self.product_name)
        folded = product.casefold()
        if (
            not product
            or folded == name.casefold()
            or folded in _GENERIC_NAMES
            or any(hint in folded for hint in _OS_PRODUCT_HINTS)
        ):
            product = ""
        if product:
            return product
        company = _clean(self.company)
        if company and company.casefold() != name.casefold():
            return f"{company} 出品"
        return ""

    def version_label(self) -> str:
        return _clean(self.product_version) or _clean(self.file_version)

    def detail_text(self) -> str:
        lines: list[str] = []
        summary = _clean(self.file_description) or _clean(self.product_name)
        if summary:
            lines.append(summary)
        comments = _clean(self.comments)
        if comments and comments.casefold() != summary.casefold():
            lines.append(comments)
        company = _clean(self.company)
        if company:
            lines.append(f"发行商：{company}")
        file_version = _clean(self.file_version)
        product_version = _clean(self.product_version)
        if file_version and file_version != product_version:
            lines.append(f"文件版本：{file_version}")
        copyright_text = _clean(self.copyright)
        if copyright_text:
            lines.append(f"版权：{copyright_text}")
        return "\n".join(lines)


def program_fields(path: str | Path | None, fallback_name: str = "") -> Dict[str, str]:
    """返回可直接填入工具表单的字段：name / description / version / detail。"""
    keys = ("name", "description", "version", "detail")
    if not path:
        return {key: (fallback_name if key == "name" else "") for key in keys}

    try:
        resolved = resolve_launch_path(path) or str(path)
        target = Path(resolved)
        fallback = (
            fallback_name.strip()
            or (target.name if target.is_dir() else target.stem)
            or target.name
            or Path(str(path)).stem
            or Path(str(path)).name
            or "未命名工具"
        )
    except Exception:
        fallback = fallback_name.strip() or "未命名工具"
        target = None

    metadata = read_program_metadata(target)
    name = metadata.display_name(fallback)
    return {
        "name": name,
        "description": metadata.description_for(name),
        "version": metadata.version_label(),
        "detail": metadata.detail_text(),
    }


def _version_dll():
    """延迟加载并声明 version.dll 的签名，避免 64 位下指针被截断。"""
    global _VERSION_DLL
    if _VERSION_DLL is None:
        from ctypes import wintypes

        dll = ctypes.WinDLL("version", use_last_error=True)
        dll.GetFileVersionInfoSizeW.argtypes = [
            wintypes.LPCWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        dll.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        dll.GetFileVersionInfoW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.LPVOID,
        ]
        dll.GetFileVersionInfoW.restype = wintypes.BOOL
        dll.VerQueryValueW.argtypes = [
            wintypes.LPCVOID,
            wintypes.LPCWSTR,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.UINT),
        ]
        dll.VerQueryValueW.restype = wintypes.BOOL
        _VERSION_DLL = dll
    return _VERSION_DLL


_VERSION_DLL = None


def _query_string(dll, block, path: str) -> str:
    ptr = ctypes.c_void_p()
    length = ctypes.c_uint()
    if not dll.VerQueryValueW(block, path, ctypes.byref(ptr), ctypes.byref(length)):
        return ""
    if not ptr.value or not length.value:
        return ""
    return _clean(ctypes.wstring_at(ptr.value, length.value))


def _query_translations(dll, block) -> list[tuple[int, int]]:
    from ctypes import wintypes

    ptr = ctypes.c_void_p()
    length = ctypes.c_uint()
    if not dll.VerQueryValueW(
        block, r"\VarFileInfo\Translation", ctypes.byref(ptr), ctypes.byref(length)
    ):
        return []
    if not ptr.value or length.value < 4:
        return []
    count = min(length.value // 4, 8)
    words = ctypes.cast(ptr.value, ctypes.POINTER(wintypes.WORD))
    return [(words[index * 2], words[index * 2 + 1]) for index in range(count)]


def _query_fixed_versions(dll, block) -> tuple[str, str]:
    """字符串缺失时，退回 VS_FIXEDFILEINFO 里的数字版本。"""
    ptr = ctypes.c_void_p()
    length = ctypes.c_uint()
    if not dll.VerQueryValueW(block, "\\", ctypes.byref(ptr), ctypes.byref(length)):
        return "", ""
    if not ptr.value or length.value < ctypes.sizeof(_VsFixedFileInfo):
        return "", ""
    info = ctypes.cast(ptr.value, ctypes.POINTER(_VsFixedFileInfo)).contents
    if info.dwSignature != 0xFEEF04BD:
        return "", ""

    def fmt(high: int, low: int) -> str:
        return f"{(high >> 16) & 0xFFFF}.{high & 0xFFFF}.{(low >> 16) & 0xFFFF}.{low & 0xFFFF}"

    return (
        fmt(info.dwFileVersionMS, info.dwFileVersionLS),
        fmt(info.dwProductVersionMS, info.dwProductVersionLS),
    )


def read_program_metadata(path: str | Path | None) -> ProgramMetadata:
    """读取程序文件的版本资源；非 Windows、文件不存在或读取失败时返回空信息。"""
    if not path or sys.platform != "win32":
        return ProgramMetadata()
    try:
        resolved = resolve_launch_path(path) or str(path)
        target = Path(resolved)
        if not target.is_file():
            return ProgramMetadata()

        dll = _version_dll()
        handle = ctypes.c_uint()
        size = dll.GetFileVersionInfoSizeW(str(target), ctypes.byref(handle))
        if not size:
            return ProgramMetadata()
        block = ctypes.create_string_buffer(size)
        if not dll.GetFileVersionInfoW(str(target), 0, size, block):
            return ProgramMetadata()

        values: Dict[str, str] = {}
        translations = _query_translations(dll, block) or [(0x0409, 0x04B0), (0x0000, 0x04B0)]
        for lang, codepage in translations:
            prefix = f"\\StringFileInfo\\{lang:04x}{codepage:04x}\\"
            for key in _VERSION_FIELDS:
                if values.get(key):
                    continue
                value = _query_string(dll, block, prefix + key)
                if value:
                    values[key] = value

        fixed_file, fixed_product = _query_fixed_versions(dll, block)
        return ProgramMetadata(
            product_name=values.get("ProductName", "").strip(),
            file_description=values.get("FileDescription", "").strip(),
            product_version=(values.get("ProductVersion") or fixed_product).strip(),
            file_version=(values.get("FileVersion") or fixed_file).strip(),
            company=values.get("CompanyName", "").strip(),
            copyright=values.get("LegalCopyright", "").strip(),
            comments=values.get("Comments", "").strip(),
        )
    except Exception:
        # 版本资源千奇百怪，读不出来是常态；导入流程不能因此失败。
        return ProgramMetadata()
