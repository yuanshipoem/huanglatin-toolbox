"""把 APP_VERSION 转成 PyInstaller 可用的 Windows 版本资源。"""

from __future__ import annotations

from pathlib import Path

from core.update import parse_version

COMPANY = "tony·黄"
PRODUCT = "黄拉丁工具箱"
EXE_NAME = "黄拉丁工具箱.exe"


def numeric_version(version: str) -> tuple[int, int, int, int]:
    parts = parse_version(version)
    parts = (parts + (0, 0, 0, 0))[:4]
    while len(parts) < 4:
        parts = parts + (0,)
    return parts  # type: ignore[return-value]


def version_text(version: str) -> str:
    return ".".join(str(part) for part in numeric_version(version))


def render_version_info(version: str) -> str:
    numeric = numeric_version(version)
    text = version_text(version)
    return f"""# 自动生成，不要手改；版本来自 core/models.py 的 APP_VERSION。
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={numeric},
    prodvers={numeric},
    mask=0x3F,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904b0',
        [StringStruct('CompanyName', '{COMPANY}'),
         StringStruct('FileDescription', '{PRODUCT}'),
         StringStruct('FileVersion', '{text}'),
         StringStruct('InternalName', 'HuangLatinToolbox'),
         StringStruct('LegalCopyright', 'Copyright (c) {COMPANY}'),
         StringStruct('OriginalFilename', '{EXE_NAME}'),
         StringStruct('ProductName', '{PRODUCT}'),
         StringStruct('ProductVersion', '{text}')]
      )
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def write_version_info(path: str | Path, version: str) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_version_info(version), encoding="utf-8")
    return target
