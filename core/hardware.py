"""本机硬件信息采集。

静态信息（CPU 型号、主板、显卡等）一次性扫描；动态指标（CPU / 内存 / 网络）
由界面层定时采样。Windows 下通过 PowerShell + CIM 获取 WMI 字段，
其余平台退化为 platform / psutil 提供的信息。
"""

from __future__ import annotations

import json
import platform
import subprocess
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

try:
    import psutil  # type: ignore
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore


@dataclass
class HardwareSnapshot:
    """一次性硬件概览。"""

    cpu_name: str = "未知"
    cpu_physical: int = 0
    cpu_logical: int = 0
    cpu_max_mhz: float = 0.0
    memory_total: int = 0
    motherboard: str = "未知"
    bios: str = "未知"
    gpu_names: List[str] = field(default_factory=list)
    os_name: str = ""
    os_version: str = ""
    architecture: str = ""
    boot_time: float = 0.0
    disks: List[Dict[str, Any]] = field(default_factory=list)
    network_ips: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    # 扩展信息（WMI / 系统接口补充）
    memory_sticks: List[str] = field(default_factory=list)   # "16.0 GB @ 3200 MHz"
    disk_models: List[str] = field(default_factory=list)     # "型号 (500 GB)"
    audio_device: str = ""
    net_adapter: str = ""
    battery: str = ""
    computer_model: str = ""
    install_date: str = ""
    computer_name: str = ""
    screen_info: str = ""     # 分辨率 / 刷新率，界面层用 Qt 补齐

    @property
    def memory_gb(self) -> str:
        return f"{self.memory_total / (1024 ** 3):.1f} GB" if self.memory_total else "未知"

    @property
    def uptime_text(self) -> str:
        if not self.boot_time:
            return "未知"
        seconds = max(0, int(time.time() - self.boot_time))
        days, remainder = divmod(seconds, 86400)
        hours, remainder = divmod(remainder, 3600)
        minutes, _ = divmod(remainder, 60)
        if days:
            return f"{days} 天 {hours} 小时 {minutes} 分"
        if hours:
            return f"{hours} 小时 {minutes} 分"
        return f"{minutes} 分钟"


_PS_SCRIPT = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
$cpu = (Get-CimInstance Win32_Processor | Select-Object -First 1).Name
$board = (Get-CimInstance Win32_BaseBoard | Select-Object -First 1).Product
$bios = (Get-CimInstance Win32_BIOS | Select-Object -First 1).SMBIOSBIOSVersion
$gpus = @(Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }) -join '||'
$sticks = @()
Get-CimInstance Win32_PhysicalMemory | ForEach-Object {
    $speed = $_.ConfiguredClockSpeed; if (-not $speed) { $speed = $_.Speed }
    $gb = [math]::Round($_.Capacity / 1GB, 1)
    if ($speed) { $sticks += ("{0} GB @ {1} MHz" -f $gb, $speed) } else { $sticks += ("{0} GB" -f $gb) }
}
$drives = @()
Get-CimInstance Win32_DiskDrive | ForEach-Object {
    $gb = [math]::Round($_.Size / 1GB, 0)
    if ($gb) { $drives += ("{0} ({1} GB)" -f $_.Model, $gb) } else { $drives += $_.Model }
}
$audioDev = Get-CimInstance Win32_SoundDevice | Select-Object -First 1
$audio = if ($audioDev) { if ($audioDev.Product) { $audioDev.Product } else { $audioDev.Name } } else { $null }
$netAdapter = (Get-CimInstance Win32_NetworkAdapter -Filter "NetEnabled=True" | Select-Object -First 1).Name
$bat = Get-CimInstance Win32_Battery | Select-Object -First 1
$batText = if ($bat) { ("电量 {0}%" -f $bat.EstimatedChargeRemaining) } else { "" }
$cs = Get-CimInstance Win32_ComputerSystem | Select-Object -First 1
$computerModel = if ($cs) { ("{0} {1}" -f $cs.Manufacturer, $cs.Model).Trim() } else { "" }
$osInfo = Get-CimInstance Win32_OperatingSystem | Select-Object -First 1
$installDate = if ($osInfo -and $osInfo.InstallDate) { $osInfo.InstallDate.ToString('yyyy-MM-dd') } else { "" }
$bootEpoch = 0
if ($osInfo -and $osInfo.LastBootUpTime) {
    try { $bootEpoch = [DateTimeOffset]::Parse($osInfo.LastBootUpTime).ToUnixTimeSeconds() } catch { $bootEpoch = 0 }
}
[pscustomobject]@{
    cpu = $cpu; board = $board; bios = $bios; gpu = $gpus
    sticks = ($sticks -join '||'); drives = ($drives -join '||')
    audio = $audio; netAdapter = $netAdapter; battery = $batText
    computerModel = $computerModel; installDate = $installDate; bootEpoch = $bootEpoch
} | ConvertTo-Json -Compress
"""


# OEM 常把整机型号写成这些占位串，直接显示会暴露成「ASUS System Product Name」。
_PLACEHOLDER_MODELS = (
    "system product name",
    "to be filled by o.e.m.",
    "default string",
    "system manufacturer",
    "not available",
    "not specified",
    "undefined",
)


def _clean_model(raw: str) -> str:
    """把 OEM 占位机型名清洗成空串；正常型号保留但压掉重复空白。"""
    text = " ".join(str(raw or "").split())
    if not text:
        return ""
    lowered = text.lower()
    if any(token in lowered for token in _PLACEHOLDER_MODELS):
        return ""
    return text


def _query_cim() -> Dict[str, Any]:
    """读取 WMI 字段；失败时返回空字典（不影响其余信息展示）。"""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _PS_SCRIPT],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
            creationflags=flags,
        )
        if completed.returncode != 0:
            return {}
        text = completed.stdout.strip()
        if not text:
            return {}
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _disk_usage() -> List[Dict[str, Any]]:
    if psutil is None:
        return []
    result: List[Dict[str, Any]] = []
    seen = set()
    try:
        partitions = psutil.disk_partitions(all=False)
    except Exception:
        return []
    for part in partitions:
        device = part.device or part.mountpoint
        if device in seen:
            continue
        seen.add(device)
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except Exception:
            continue
        result.append(
            {
                "device": device,
                "mount": part.mountpoint,
                "total": usage.total,
                "used": usage.used,
                "percent": usage.percent,
                "fstype": part.fstype,
            }
        )
        if len(result) >= 6:
            break
    return result


def _network_ips() -> List[str]:
    if psutil is None:
        return []
    ips: List[str] = []
    try:
        for name, addresses in psutil.net_if_addrs().items():
            if not any(token in name.lower() for token in ("loopback", "virtual", "v ethernet")):
                for address in addresses:
                    if getattr(psutil, "AF_INET", -1) == address.family and not address.address.startswith("127."):
                        ips.append(f"{name}: {address.address}")
                        break
    except Exception:
        return []
    return ips[:6]


def _cpu_brand_fast() -> str:
    """Windows 注册表里的商品名，比 platform.processor() 的家族串可读。

    快速扫描不等 WMI 时用它先顶上；WMI 回来后再用 CIM 的值覆盖。
    """
    if platform.system() != "Windows":
        return platform.processor() or ""
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "ProcessorNameString")
        return str(value or "").strip()
    except Exception:
        return platform.processor() or ""


def collect_snapshot(include_wmi: bool = True) -> HardwareSnapshot:
    """采集一次静态硬件概览。可在后台线程中调用。

    include_wmi=False 时跳过较慢的 WMI 查询，先给出处理器核心数、内存、磁盘等快速信息。
    """
    snapshot = HardwareSnapshot()
    cim = _query_cim() if include_wmi else {}

    snapshot.cpu_name = str(cim.get("cpu") or "").strip() or _cpu_brand_fast() or "未知"
    snapshot.motherboard = str(cim.get("board") or "未知").strip()
    snapshot.bios = str(cim.get("bios") or "未知").strip()
    gpu_value = str(cim.get("gpu") or "").strip()
    snapshot.gpu_names = [name.strip() for name in gpu_value.split("||") if name.strip()]

    # 扩展 WMI 字段（缺项时保持为空，界面层自动跳过对应行）
    snapshot.memory_sticks = [s.strip() for s in str(cim.get("sticks") or "").split("||") if s.strip()]
    snapshot.disk_models = [s.strip() for s in str(cim.get("drives") or "").split("||") if s.strip()]
    snapshot.audio_device = str(cim.get("audio") or "").strip()
    snapshot.net_adapter = str(cim.get("netAdapter") or "").strip()
    snapshot.battery = str(cim.get("battery") or "").strip()
    snapshot.computer_model = _clean_model(str(cim.get("computerModel") or ""))
    snapshot.install_date = str(cim.get("installDate") or "").strip()
    # CIM 的 LastBootUpTime 比 psutil 更权威：psutil 在某些系统取不到时会给 0，
    # 报告里就变成「运行时间：未知」。只有在拿到有效值时才覆盖。
    try:
        cim_boot = float(cim.get("bootEpoch") or 0)
    except (TypeError, ValueError):
        cim_boot = 0.0
    if cim_boot:
        snapshot.boot_time = cim_boot

    # 与 WMI 无关的快速信息
    snapshot.computer_name = platform.node() or "未知"
    snapshot.os_name = platform.system()
    snapshot.os_version = platform.version()
    snapshot.architecture = platform.machine()

    if psutil is None:
        snapshot.errors.append("缺少 psutil：动态指标不可用")
        return snapshot

    snapshot.cpu_physical = psutil.cpu_count(logical=False) or 0
    snapshot.cpu_logical = psutil.cpu_count(logical=True) or 0
    try:
        snapshot.cpu_max_mhz = float((psutil.cpu_freq() or type("F", (), {"max": 0})()).max or 0)
    except Exception:
        snapshot.cpu_max_mhz = 0.0
    snapshot.memory_total = psutil.virtual_memory().total
    snapshot.boot_time = cim_boot or psutil.boot_time()
    snapshot.disks = _disk_usage()
    snapshot.network_ips = _network_ips()
    return snapshot


class MetricsSampler:
    """连续采样 CPU / 内存 / 网络速率。"""

    def __init__(self) -> None:
        self._primed = False
        self._last_net: Optional[tuple] = None
        self._last_time = time.monotonic()

    def sample(self) -> Dict[str, float]:
        metrics = {
            "cpu": 0.0,
            "memory": 0.0,
            "memory_used": 0.0,
            "net_up": 0.0,
            "net_down": 0.0,
            "cpu_mhz": 0.0,
        }
        if psutil is None:
            return metrics

        if not self._primed:
            psutil.cpu_percent(interval=None)
            self._primed = True

        metrics["cpu"] = float(psutil.cpu_percent(interval=None))
        memory = psutil.virtual_memory()
        metrics["memory"] = float(memory.percent)
        metrics["memory_used"] = float(memory.used)

        try:
            frequency = psutil.cpu_freq()
            if frequency is not None:
                metrics["cpu_mhz"] = float(frequency.current or 0)
        except Exception:
            pass

        now = time.monotonic()
        try:
            counters = psutil.net_io_counters()
            current = (counters.bytes_sent, counters.bytes_recv)
            if self._last_net is not None:
                elapsed = max(0.001, now - self._last_time)
                metrics["net_up"] = max(0.0, (current[0] - self._last_net[0]) / elapsed)
                metrics["net_down"] = max(0.0, (current[1] - self._last_net[1]) / elapsed)
            self._last_net = current
        except Exception:
            pass
        self._last_time = now
        return metrics


# ---------------------------------------------------------------------------
# 温度探测：nvidia-smi（GPU）+ ACPI 热区（CPU/主板），全部静默降级
# ---------------------------------------------------------------------------

_TEMP_PS_SCRIPT = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
$zones = @()
Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature |
    Where-Object { $_.CurrentTemperature -gt 0 } |
    ForEach-Object { $zones += [math]::Round($_.CurrentTemperature / 10.0 - 273.15, 1) }
[pscustomobject]@{ zones = ($zones -join '||') } | ConvertTo-Json -Compress
"""


def probe_temperatures(should_continue=None) -> Dict[str, float]:
    """探测 CPU / GPU 温度（摄氏度）。取不到时对应键为 0.0，界面层据此降级。

    should_continue：两次子进程调用之间给调用方一次"还要不要继续"的机会。
    温度线程据此能在离开页面后尽快退出，而不是卡在 PowerShell 上跑完一整轮。
    """
    temps = {"cpu": 0.0, "gpu": 0.0}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    # GPU：NVIDIA 驱动自带的 nvidia-smi
    try:
        completed = subprocess.run(
            ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            creationflags=flags,
        )
        for line in completed.stdout.splitlines():
            line = line.strip()
            if line.isdigit():
                value = float(line)
                if 0 < value < 120:
                    temps["gpu"] = value
                break
    except Exception:
        pass

    if should_continue is not None and not should_continue():
        return temps

    # CPU：ACPI 热区（部分系统需要管理员权限才能读取）
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", _TEMP_PS_SCRIPT],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=4,
            creationflags=flags,
        )
        text = completed.stdout.strip()
        if text:
            data = json.loads(text)
            zones = [float(v) for v in str(data.get("zones", "")).split("||") if v]
            if zones:
                temps["cpu"] = max(zones)
    except Exception:
        pass

    return temps
