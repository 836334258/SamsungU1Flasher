# -*- coding: utf-8 -*-
"""三星美版 U1 一键刷机工具核心逻辑模块（v1.2.0）。

封装 topjohnwu/samloader-rs CLI 与 Android Platform Tools (ADB)，
提供型号规范化、6 道防变砖安全闸（机型硬件强校验、BL 防回滚、电量阈值、
磁盘空间检测、原机档案持久化、跨刷模式防呆）、Windows 三星驱动/端口检测、
ADB 自动读机、Shizuku 一键激活及免 Root ADB 工具能力。
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional, Sequence


ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
PERCENT_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%")
VERSION_LINE_RE = re.compile(r"^[A-Z0-9]+/[A-Z0-9]+/[A-Z0-9]+(?:/[A-Z0-9]+)?$")
MODEL_CORE_RE = re.compile(r"^(?:SM-)?([A-Z]\d{3,4})([A-Z0-9]{0,3})$")
SAMSUNG_BUILD_TAIL_RE = re.compile(r"([A-Z]\d{3,4}[A-Z0-9]{7,12})$")
BATTERY_LEVEL_RE = re.compile(r"^\s*level:\s*(\d+)\s*$", re.MULTILINE)

# 北美高通同硬件互刷家族（U / U1 / W 共享硬件平台）
NORTH_AMERICA_FAMILY = {"U", "U1", "W"}
# 大中华区高通同硬件互刷区域（0 系机型：国行 CHC / 港版 TGY / 台版 BRI）
GREATER_CHINA_CSCS = {"CHC", "TGY", "BRI"}
NORTH_AMERICA_CSCS = {"XAA", "TMB", "ATT", "VZW", "CHA", "XAC", "XAR", "AIO", "TMK"}

GREATER_CHINA_OPTIONS: List[tuple[str, str, str, str]] = [
    ("CHC", "国行公开版 (CHC)", "CHC (国行公开版)", "国行系统生态完整、内置通话录音与三星 Pay，适合大陆日常使用"),
    ("TGY", "港版公开版 (TGY)", "TGY (港版)", "原生内置完整 Google 服务、无运营商定制，支持简体/繁体中文"),
    ("BRI", "台版公开版 (BRI)", "BRI (台版)", "原生内置完整 Google 服务、台湾地区网络与系统配置，支持简体/繁体中文"),
]

MIN_SAFE_BATTERY_PCT = 35
MIN_FREE_DISK_GB = 20.0
SAMSUNG_USB_DRIVER_URL = "https://developer.samsung.com/android-usb-driver"

CSC_PRESETS: List[str] = [
    "XAA (美版公开无锁)",
    "TMB (美版 T-Mobile)",
    "ATT (美版 AT&T)",
    "VZW (美版 Verizon)",
    "CHA (美版 Spectrum)",
    "XAC (加版公开无锁)",
    "CHC (国行公开版)",
    "TGY (港版)",
    "BRI (台版)",
    "EUX (欧版通用)",
    "KOO (韩版无锁)",
]

COMMON_U1_CSCS: List[str] = [
    "XAA",
    "TMB",
    "ATT",
    "VZW",
    "CHA",
    "XAR",
    "AIO",
    "TMK",
]


def extract_csc_code(raw: str) -> str:
    """从用户输入或带中文注释的下拉项（如 'XAA (美版公开无锁)'）中提取 3 位 CSC 代码。"""
    cleaned = (raw or "").strip().upper()
    if not cleaned:
        return ""
    token = re.split(r"[\s(\[（\-]+", cleaned, maxsplit=1)[0]
    return token


def logs_dir() -> Path:
    """返回本地日志持久化目录。"""
    path = app_base_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


class DailyFileLogger:
    """将运行日志按天自动追加持久化到 logs/flasher_YYYYMMDD.log。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def current_log_file(self) -> Path:
        day = datetime.now().strftime("%Y%m%d")
        return logs_dir() / f"flasher_{day}.log"

    def write_line(self, text: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {text}\n"
        with self._lock:
            try:
                with self.current_log_file().open("a", encoding="utf-8") as fp:
                    fp.write(line)
            except OSError:
                pass


def calculate_dir_size_bytes(folder: Path) -> int:
    """递归计算目录总字节数。"""
    if not folder.exists() or not folder.is_dir():
        return 0
    total = 0
    for root_str, _, files in os.walk(folder):
        for name in files:
            try:
                total += (Path(root_str) / name).stat().st_size
            except OSError:
                pass
    return total


def format_bytes(num_bytes: int) -> str:
    """将字节数格式化为易读单位。"""
    if num_bytes <= 0:
        return "0 MB"
    gb = num_bytes / (1024 ** 3)
    if gb >= 0.1:
        return f"{gb:.2f} GB"
    mb = num_bytes / (1024 ** 2)
    return f"{mb:.1f} MB"


def format_speed(bytes_per_sec: float) -> str:
    """将下载速率（字节/秒）格式化为易读单位。"""
    if bytes_per_sec <= 0:
        return "0 MB/s"
    mb = bytes_per_sec / (1024 ** 2)
    if mb >= 0.1:
        return f"{mb:.1f} MB/s"
    kb = bytes_per_sec / 1024
    if kb >= 1:
        return f"{kb:.0f} KB/s"
    return f"{bytes_per_sec:.0f} B/s"


def format_duration(seconds: float) -> str:
    """将秒数格式化为 MM:SS（超 1 小时为 HH:MM:SS）。"""
    total = max(0, int(seconds))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours:02d}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


class _WinIoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


_WIN_KERNEL32 = None


def _get_win_kernel32():
    global _WIN_KERNEL32
    if _WIN_KERNEL32 is None:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.GetProcessIoCounters.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WinIoCounters)]
        k32.GetProcessIoCounters.restype = ctypes.c_int
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.restype = ctypes.c_int
        _WIN_KERNEL32 = k32
    return _WIN_KERNEL32


def get_process_io_bytes(pid: int) -> Optional[tuple[int, int]]:
    """只读查询 Windows 子进程累计 I/O 字节数 (read_bytes, write_bytes)，用于估算校验与刷写进度。"""
    if os.name != "nt" or pid <= 0:
        return None
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    try:
        kernel32 = _get_win_kernel32()
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, int(pid))
    except Exception:
        return None
    if not handle:
        return None
    try:
        counters = _WinIoCounters()
        ok = kernel32.GetProcessIoCounters(handle, ctypes.byref(counters))
        if not ok:
            return None
        return int(counters.ReadTransferCount), int(counters.WriteTransferCount)
    except Exception:
        return None
    finally:
        try:
            kernel32.CloseHandle(handle)
        except Exception:
            pass


@dataclass
class DownloadProgressSnapshot:
    """下载目录实时文件进度快照。"""

    completed_files: List[tuple[str, str, int]] = field(default_factory=list)
    active_parts: List[tuple[str, str, int]] = field(default_factory=list)
    total_bytes: int = 0


def _firmware_component_tag(filename: str) -> str:
    upper = filename.upper()
    for prefix in ("HOME_CSC_", "CSC_", "BL_", "AP_", "CP_", "USERDATA_"):
        if upper.startswith(prefix):
            return prefix.rstrip("_")
    return filename.split("_", 1)[0] or filename


def scan_download_progress(folder: Path) -> DownloadProgressSnapshot:
    """扫描 samloader 下载目录中的已完成包与写入中的 .part 文件大小。"""
    snap = DownloadProgressSnapshot()
    if not folder.exists() or not folder.is_dir():
        return snap
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return snap

    for entry in entries:
        try:
            if not entry.is_file():
                continue
            name = entry.name
            lower = name.lower()
            if lower.endswith(".part.meta") or lower.endswith(".meta"):
                continue
            size = entry.stat().st_size
        except OSError:
            continue

        tag = _firmware_component_tag(name)
        if lower.endswith(".part"):
            snap.active_parts.append((tag, name, size))
            snap.total_bytes += size
        elif lower.endswith(".tar.md5") or lower.endswith(".tar") or lower.endswith(".zip"):
            snap.completed_files.append((tag, name, size))
            snap.total_bytes += size

    snap.completed_files.sort(key=lambda item: item[1])
    snap.active_parts.sort(key=lambda item: item[2], reverse=True)
    return snap


def clear_firmware_cache(folder: Path) -> tuple[int, int]:
    """安全清空固件缓存目录内容，绝不触碰磁盘根目录或 backups 目录。

    返回 (删除的条目数, 释放的字节数)。
    """
    resolved = folder.resolve()
    if resolved == resolved.parent or resolved == app_base_dir().resolve():
        raise ValueError("拒绝清理危险目录（不能为磁盘根目录或程序根目录）")
    if resolved == backup_dir().resolve():
        raise ValueError("拒绝清理原机档案备份目录 backups")
    if not resolved.exists() or not resolved.is_dir():
        return 0, 0

    freed = calculate_dir_size_bytes(resolved)
    removed = 0
    for child in list(resolved.iterdir()):
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=False)
        else:
            child.unlink()
        removed += 1
    return removed, freed


@dataclass
class ModelNormalizeResult:
    """型号规范化结果。"""

    raw_input: str
    target_model: str
    valid: bool
    message: str
    warning: str = ""


@dataclass
class FirmwareVersionInfo:
    """FUS 返回的固件版本信息。"""

    full_version: str
    pda: str
    csc: str
    cp: str
    bl_bit: str
    bl_decimal: Optional[int]
    is_latest: bool = False

    @property
    def download_version_arg(self) -> str:
        """供 samloader download -v 使用的版本字符串（PDA/CSC/MODEM）。"""
        return f"{self.pda}/{self.csc}/{self.cp}"

    @property
    def bl_display(self) -> str:
        if not self.bl_bit:
            return "未知"
        if self.bl_decimal is not None and not self.bl_bit.isdigit():
            return f"{self.bl_bit} (十进制 {self.bl_decimal})"
        return self.bl_bit

    @property
    def display_label(self) -> str:
        tag = "【最新】" if self.is_latest else ""
        return f"{tag}{self.full_version}  [BL位: {self.bl_display}]"


@dataclass
class FirmwareFiles:
    """待刷入的四件套固件路径。"""

    bl: Optional[Path] = None
    ap: Optional[Path] = None
    cp: Optional[Path] = None
    csc: Optional[Path] = None

    def missing_names(self, use_home_csc: bool) -> List[str]:
        missing: List[str] = []
        if not self.bl:
            missing.append("BL")
        if not self.ap:
            missing.append("AP")
        if not self.cp:
            missing.append("CP")
        if not self.csc:
            missing.append("HOME_CSC" if use_home_csc else "CSC")
        return missing

    def all_files(self) -> List[Path]:
        return [p for p in (self.bl, self.ap, self.cp, self.csc) if p is not None]

    def is_complete(self) -> bool:
        return all(p is not None for p in (self.bl, self.ap, self.cp, self.csc))


@dataclass
class AdbDeviceInfo:
    """通过 ADB 读取到的开机设备信息。"""

    serial: str
    state: str
    model: str = ""
    android_version: str = ""
    pda: str = ""
    bootloader: str = ""
    bl_bit: str = ""
    bl_decimal: Optional[int] = None
    active_csc: str = ""
    original_csc: str = ""
    security_patch: str = ""
    kernel: str = ""
    battery_level: Optional[int] = None

    @property
    def bl_display(self) -> str:
        if not self.bl_bit:
            return "未知"
        if self.bl_decimal is not None and not self.bl_bit.isdigit():
            return f"{self.bl_bit} (十进制 {self.bl_decimal})"
        return self.bl_bit

    def summary_line(self) -> str:
        csc_text = self.active_csc or "未知"
        if self.original_csc and self.original_csc != self.active_csc:
            csc_text = f"{csc_text}(原厂 {self.original_csc})"
        batt = f"{self.battery_level}%" if self.battery_level is not None else "未知"
        parts = [
            f"型号: {self.model or '未知'}",
            f"Android {self.android_version or '?'}",
            f"版本: {self.pda or self.bootloader or '未知'}",
            f"BL位: {self.bl_display}",
            f"CSC: {csc_text}",
            f"电量: {batt}",
        ]
        return " | ".join(parts)


@dataclass
class BackupDeviceProfile:
    """持久化保存的原机档案（用于一键还原原厂与救砖参考）。"""

    model: str
    active_csc: str
    original_csc: str
    pda: str
    bl_bit: str
    bl_decimal: Optional[int]
    serial: str = ""
    saved_at: str = ""
    pit_backup_path: str = ""

    @property
    def restore_csc(self) -> str:
        """优先使用原机激活 CSC，其次原厂 CSC，兜底 XAA。"""
        for code in (self.active_csc, self.original_csc):
            c = (code or "").strip().upper()
            if len(c) == 3 and c.isalnum():
                return c
        return "XAA"

    def display_summary(self) -> str:
        csc_detail = self.restore_csc
        if self.original_csc and self.original_csc != self.restore_csc:
            csc_detail = f"{self.restore_csc} / 原厂 {self.original_csc}"
        pit_note = "已备份 PIT" if (self.pit_backup_path and Path(self.pit_backup_path).is_file()) else "未备份 PIT"
        return (
            f"原机档案：{self.model} | CSC: {csc_detail} | "
            f"原版本: {self.pda or '未知'} (BL位: {self.bl_bit or '?'}) | {pit_note}"
        )


@dataclass
class DriverCheckResult:
    """Windows 三星 USB 驱动与端口检测结果。"""

    samsung_devices: List[str] = field(default_factory=list)
    modem_ports: List[str] = field(default_factory=list)
    adb_interfaces: List[str] = field(default_factory=list)
    problem_devices: List[str] = field(default_factory=list)
    raw_error: str = ""

    @property
    def has_any_device(self) -> bool:
        return bool(self.samsung_devices or self.modem_ports or self.adb_interfaces)

    def summary_text(self) -> str:
        if self.raw_error:
            return f"驱动检测异常：{self.raw_error}"
        if self.problem_devices:
            return f"发现异常驱动设备：{'; '.join(self.problem_devices[:2])}（请安装/重装三星官方 USB 驱动）"
        tags: List[str] = []
        if self.modem_ports:
            tags.append(f"三星调制解调器/挖煤口({len(self.modem_ports)})")
        if self.adb_interfaces:
            tags.append(f"ADB 调试接口({len(self.adb_interfaces)})")
        if self.samsung_devices and not tags:
            tags.append(f"三星 USB 设备({len(self.samsung_devices)})")
        if tags:
            return "驱动正常：" + " + ".join(tags)
        return "当前未检测到三星 USB/ADB/挖煤端口（请插稳数据线并确认已安装三星官方 USB 驱动）"


@dataclass
class SafetyCheckReport:
    """防变砖安全闸综合校验报告。"""

    passed: bool
    blockers: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


def app_base_dir() -> Path:
    """返回应用所在目录（打包后为 exe 所在目录，源码运行为脚本目录）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def backup_dir() -> Path:
    path = app_base_dir() / "backups"
    path.mkdir(parents=True, exist_ok=True)
    return path


def backup_profile_path() -> Path:
    return backup_dir() / "backup_profile.json"


def load_backup_profile() -> Optional[BackupDeviceProfile]:
    """读取已保存的原机档案。"""
    path = backup_profile_path()
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        orig = raw.get("original") if isinstance(raw, dict) else None
        if not isinstance(orig, dict) or not orig.get("model"):
            return None
        return BackupDeviceProfile(
            model=str(orig.get("model", "")),
            active_csc=str(orig.get("active_csc", "")),
            original_csc=str(orig.get("original_csc", "")),
            pda=str(orig.get("pda", "")),
            bl_bit=str(orig.get("bl_bit", "")),
            bl_decimal=orig.get("bl_decimal"),
            serial=str(orig.get("serial", "")),
            saved_at=str(orig.get("saved_at", "")),
            pit_backup_path=str(orig.get("pit_backup_path", "")),
        )
    except Exception:
        return None


def save_backup_profile(
    info: AdbDeviceInfo,
    force_overwrite: bool = False,
    pit_path: Optional[Path] = None,
) -> tuple[BackupDeviceProfile, bool]:
    """保存原机档案；默认仅首次写入 original 防止刷成 U1 后把原 U 机档案覆盖掉。

    返回 (当前原机档案, 是否更新了 original)。
    """
    path = backup_profile_path()
    existing_raw: dict = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing_raw = loaded
        except Exception:
            existing_raw = {}

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    current_entry = BackupDeviceProfile(
        model=info.model,
        active_csc=info.active_csc,
        original_csc=info.original_csc,
        pda=info.pda,
        bl_bit=info.bl_bit,
        bl_decimal=info.bl_decimal,
        serial=info.serial,
        saved_at=now_str,
        pit_backup_path=str(pit_path) if pit_path else "",
    )

    updated_original = False
    existing_orig = existing_raw.get("original")
    if force_overwrite or not isinstance(existing_orig, dict) or not existing_orig.get("model"):
        if isinstance(existing_orig, dict) and existing_orig.get("pit_backup_path") and not current_entry.pit_backup_path:
            current_entry.pit_backup_path = str(existing_orig.get("pit_backup_path"))
        existing_raw["original"] = asdict(current_entry)
        updated_original = True
    elif pit_path:
        existing_orig["pit_backup_path"] = str(pit_path)

    existing_raw["last_seen"] = asdict(current_entry)
    path.write_text(json.dumps(existing_raw, ensure_ascii=False, indent=2), encoding="utf-8")

    saved = load_backup_profile()
    return (saved or current_entry), updated_original


def update_profile_pit_path(pit_path: Path) -> None:
    """将成功备份的 PIT 文件路径写入原机档案。"""
    path = backup_profile_path()
    data: dict = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}
    orig = data.get("original")
    if isinstance(orig, dict):
        orig["pit_backup_path"] = str(pit_path)
    else:
        data["pit_backup_path"] = str(pit_path)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _locate_bundled_binary(filename: str, fallback_to_path: bool = False) -> Optional[Path]:
    candidates: List[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "bin" / filename)
        candidates.append(Path(meipass) / filename)

    base = app_base_dir()
    candidates.append(base / "bin" / filename)
    candidates.append(base / filename)

    for candidate in candidates:
        if candidate.is_file():
            return candidate

    if fallback_to_path:
        found = shutil.which(filename)
        if found:
            return Path(found)
    return None


def locate_samloader_exe() -> Optional[Path]:
    """查找内置或同目录下的 samloader.exe。"""
    return _locate_bundled_binary("samloader.exe", fallback_to_path=False)


def locate_adb_exe() -> Optional[Path]:
    """查找内置、同目录或系统 PATH 中的 adb.exe。"""
    return _locate_bundled_binary("adb.exe", fallback_to_path=True)


def locate_app_icon() -> Optional[Path]:
    """查找内置或同目录下的 assets/app.ico 图标文件。"""
    candidates: List[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "app.ico")
    candidates.append(app_base_dir() / "assets" / "app.ico")
    for c in candidates:
        if c.is_file():
            return c
    return None


def split_samsung_model(model: str) -> Optional[tuple[str, str]]:
    """将三星型号拆分为 (基础系列代号, 地区后缀)，例如 SM-F936U1 -> ('F936', 'U1')。"""
    cleaned = re.sub(r"\s+", "", model or "").upper()
    m = MODEL_CORE_RE.match(cleaned)
    if not m:
        return None
    return m.group(1), m.group(2)


def validate_hardware_compatibility(
    device_model: str,
    target_model: str,
) -> tuple[bool, bool, str]:
    """强校验真机型号与目标刷机包型号是否硬件兼容。

    返回 (compatible, is_cross_variant, message)。
    """
    dev_parts = split_samsung_model(device_model)
    tgt_parts = split_samsung_model(target_model)
    if not dev_parts or not tgt_parts:
        return True, False, "未获取完整型号格式，跳过硬件代号自动比对。"

    dev_base, dev_suffix = dev_parts
    tgt_base, tgt_suffix = tgt_parts

    if dev_base != tgt_base:
        return (
            False,
            True,
            f"严重机型不匹配：当前手机基础型号为 {dev_base}（{device_model}），"
            f"而目标固件是 {tgt_base}（{target_model}）！强刷必变砖，已强制拦截。",
        )

    if dev_suffix == tgt_suffix:
        return True, False, f"机型完全一致：{device_model} → {target_model}（同系刷写）。"

    if dev_suffix in NORTH_AMERICA_FAMILY and tgt_suffix in NORTH_AMERICA_FAMILY:
        return (
            True,
            True,
            f"同硬件北美互刷校验通过：{device_model} → {target_model}（请务必使用 CSC 模式）。",
        )

    return (
        False,
        True,
        f"跨硬件区域硬拦截：手机型号为 {device_model}（后缀 {dev_suffix}），"
        f"目标固件为 {target_model}（后缀 {tgt_suffix}），两者分区/基带不兼容，禁止互刷！",
    )


def check_disk_space(target_dir: Path, min_gb: float = MIN_FREE_DISK_GB) -> tuple[bool, float, str]:
    """检查目标目录所在磁盘剩余空间是否满足下载并解压四件套要求。"""
    probe = target_dir.resolve()
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        usage = shutil.disk_usage(probe)
        free_gb = usage.free / (1024 ** 3)
        if free_gb < min_gb:
            return (
                False,
                free_gb,
                f"磁盘空间不足：{probe} 所在分区仅剩 {free_gb:.1f} GB（安全要求至少 {min_gb:.0f} GB），请清理空间或更换保存目录。",
            )
        return True, free_gb, f"磁盘空间充足：剩余 {free_gb:.1f} GB。"
    except OSError as exc:
        return True, 0.0, f"磁盘空间检测 skipped: {exc}"


def evaluate_flash_safety(
    target_model: str,
    target_version: Optional[FirmwareVersionInfo],
    use_home_csc: bool,
    verify_md5: bool,
    save_dir: Path,
    need_download: bool,
    adb_info: Optional[AdbDeviceInfo],
    is_update_mode: bool = False,
    target_csc: str = "",
) -> SafetyCheckReport:
    """集中执行 6 道防变砖安全闸校验。"""
    blockers: List[str] = []
    warnings: List[str] = []
    notes: List[str] = []

    # 闸 1：磁盘剩余空间（需要下载时检查）
    if need_download:
        disk_ok, _, disk_msg = check_disk_space(save_dir, MIN_FREE_DISK_GB)
        if not disk_ok:
            blockers.append(disk_msg)
        else:
            notes.append(disk_msg)

    # 闸 2：机型硬件兼容性校验 + 跨刷防呆（含国行/港版/台版跨区 CSC 防呆）
    if adb_info and adb_info.state == "device" and adb_info.model:
        compat, is_cross, compat_msg = validate_hardware_compatibility(adb_info.model, target_model)
        if not compat:
            blockers.append(compat_msg)
        else:
            notes.append(compat_msg)
            dev_csc = (adb_info.active_csc or "").strip().upper()
            tgt_csc = (target_csc or "").strip().upper()
            is_cross_region_csc = (
                bool(dev_csc and tgt_csc and dev_csc != tgt_csc)
                and (dev_csc in GREATER_CHINA_CSCS or tgt_csc in GREATER_CHINA_CSCS)
            )
            if is_cross and is_update_mode:
                blockers.append(
                    f"模式不匹配：当前手机为 {adb_info.model}，目标为 {target_model} 属于跨版本刷写，"
                    "不能使用「无损系统更新（HOME_CSC）」，请改用清空数据的跨刷模式或「一键还原原厂」。"
                )
            elif is_cross and use_home_csc:
                warnings.append(
                    f"高危提醒：{adb_info.model} → {target_model} 属于跨版本刷写，使用 HOME_CSC 极易卡开机！"
                )
            elif is_cross_region_csc and is_update_mode:
                blockers.append(
                    f"跨区模式不匹配：当前手机区域为 {dev_csc}，目标为 {tgt_csc}（国行/港版/台版跨区互刷），"
                    "不能使用「无损系统更新（HOME_CSC）」，请改用「一键刷国行 / 港版 / 台版（清空数据）」。"
                )
            elif is_cross_region_csc and use_home_csc:
                warnings.append(
                    f"高危提醒：{dev_csc} → {tgt_csc} 属于国行/港版/台版跨区刷写，使用 HOME_CSC 极易卡开机或谷歌服务异常！"
                )
            elif is_cross_region_csc:
                notes.append(f"大中华区跨区校验通过：{dev_csc} → {tgt_csc}（已采用 CSC 清空数据模式）。")

    # 闸 3：BL 防回滚校验
    if adb_info and adb_info.bl_decimal is not None and target_version and target_version.bl_decimal is not None:
        bl_ok, bl_msg = compare_bl_levels(
            adb_info.bl_bit,
            adb_info.bl_decimal,
            target_version.bl_bit,
            target_version.bl_decimal,
        )
        if bl_ok is False:
            blockers.append(bl_msg)
        elif bl_ok is True:
            notes.append(bl_msg)

    # 闸 4：电量安全闸（< 35% 拦截）
    if adb_info and adb_info.state == "device" and adb_info.battery_level is not None:
        if adb_info.battery_level < MIN_SAFE_BATTERY_PCT:
            blockers.append(
                f"电量过低拦截：当前手机电量仅 {adb_info.battery_level}%（安全底线 {MIN_SAFE_BATTERY_PCT}%），"
                "为防止刷机中途断电变砖，请先充电后再刷。"
            )
        else:
            notes.append(f"电量安全：当前电量 {adb_info.battery_level}%（≥ {MIN_SAFE_BATTERY_PCT}%）。")

    # 闸 5：MD5 校验提醒
    if not verify_md5:
        warnings.append("你取消了「刷前 MD5 校验」，建议保持勾选以防止损坏刷机包导致变砖。")
    else:
        notes.append("已开启强制 MD5 完整性校验。")

    return SafetyCheckReport(
        passed=(len(blockers) == 0),
        blockers=blockers,
        warnings=warnings,
        notes=notes,
    )


def normalize_model(raw_input: str, force_u1: bool = True) -> ModelNormalizeResult:
    """将用户输入的型号整理为标准三星型号，默认转换为美版公开无锁 U1。"""
    cleaned = re.sub(r"\s+", "", raw_input or "").upper()
    if not cleaned:
        return ModelNormalizeResult(
            raw_input=raw_input,
            target_model="",
            valid=False,
            message="请输入三星型号，例如：F936U、SM-F936U、S928U",
        )

    if not force_u1:
        normalized = cleaned if cleaned.startswith("SM-") else f"SM-{cleaned}"
        return ModelNormalizeResult(
            raw_input=raw_input,
            target_model=normalized,
            valid=True,
            message=f"保持原型号：{normalized}",
        )

    match = MODEL_CORE_RE.match(cleaned)
    if not match:
        normalized = cleaned if cleaned.startswith("SM-") else f"SM-{cleaned}"
        return ModelNormalizeResult(
            raw_input=raw_input,
            target_model=normalized,
            valid=False,
            message="型号格式无法识别，请输入如 F936U / SM-S928U / S918",
        )

    base_code, suffix = match.group(1), match.group(2)
    target = f"SM-{base_code}U1"

    if suffix == "U1":
        return ModelNormalizeResult(
            raw_input=raw_input,
            target_model=target,
            valid=True,
            message=f"目标型号：{target}（已是 U1 公开无锁型号）",
        )
    if suffix == "U":
        return ModelNormalizeResult(
            raw_input=raw_input,
            target_model=target,
            valid=True,
            message=f"已从美版运营商 {base_code}U 自动映射为：{target}",
        )
    if suffix == "":
        return ModelNormalizeResult(
            raw_input=raw_input,
            target_model=target,
            valid=True,
            message=f"已自动补全目标型号：{target}",
        )
    if suffix == "W":
        return ModelNormalizeResult(
            raw_input=raw_input,
            target_model=target,
            valid=True,
            message=f"已从加版 {base_code}W 映射为美版无锁：{target}",
            warning="注意：加版(W)跨刷美版(U1)请确认 BL 版本一致并选择 CSC 清空数据。",
        )

    return ModelNormalizeResult(
        raw_input=raw_input,
        target_model=target,
        valid=True,
        message=f"已映射为：{target}",
        warning=(
            f"高危提示：你输入的后缀为 “{suffix}”（常见于欧版/国行/港版/韩版），"
            "硬件或分区与美版 U1 不兼容！切勿给非北美版机器强刷 U1。"
        ),
    )


def normalize_greater_china_model(raw_input: str) -> ModelNormalizeResult:
    """将用户输入型号规范化为大中华区高通 0 系型号（适用于国行 CHC / 港版 TGY / 台版 BRI）。"""
    cleaned = re.sub(r"\s+", "", raw_input or "").upper()
    if not cleaned:
        return ModelNormalizeResult(
            raw_input=raw_input,
            target_model="",
            valid=False,
            message="请输入国行/港版/台版 0 系型号，例如：SM-F9360、SM-S9280、F9360",
        )

    match = MODEL_CORE_RE.match(cleaned)
    if not match:
        normalized = cleaned if cleaned.startswith("SM-") else f"SM-{cleaned}"
        return ModelNormalizeResult(
            raw_input=raw_input,
            target_model=normalized,
            valid=False,
            message="型号格式无法识别，请输入如 SM-F9360 / SM-S9280 / F9360",
        )

    base_code, suffix = match.group(1), match.group(2)
    target = f"SM-{base_code}0"

    if suffix == "0":
        return ModelNormalizeResult(
            raw_input=raw_input,
            target_model=target,
            valid=True,
            message=f"目标型号：{target}（大中华区 0 版硬件，支持国行/港版/台版互刷）",
        )
    if suffix == "":
        return ModelNormalizeResult(
            raw_input=raw_input,
            target_model=target,
            valid=True,
            message=f"已自动补全大中华区 0 版型号：{target}",
        )

    return ModelNormalizeResult(
        raw_input=raw_input,
        target_model=target,
        valid=True,
        message=f"已映射为 0 系目标型号：{target}",
        warning=(
            f"高危提示：当前型号后缀为 “{suffix}”，并非大中华区 0 版硬件（国行/港版/台版通常为 SM-xxxx0）！"
            "切勿给美版(U/U1)/欧版(B)/韩版(N)强刷国行/港版/台版固件。"
        ),
    )


def parse_bl_bit(version_str: str) -> tuple[str, Optional[int]]:
    """从三星 PDA / Bootloader / 编译编号中提取 Bootloader 二进制位（倒数第 5 位）。"""
    clean = (version_str or "").strip().upper()
    if "." in clean:
        tail_match = SAMSUNG_BUILD_TAIL_RE.search(clean)
        if tail_match:
            clean = tail_match.group(1)
        else:
            clean = clean.split(".")[-1]
    if len(clean) < 5:
        return "", None
    bit_char = clean[-5]
    if bit_char.isdigit():
        return bit_char, int(bit_char)
    if "A" <= bit_char <= "Z":
        return bit_char, 10 + (ord(bit_char) - ord("A"))
    return bit_char, None


def compare_bl_levels(
    device_bl_bit: str,
    device_bl_dec: Optional[int],
    target_bl_bit: str,
    target_bl_dec: Optional[int],
) -> tuple[Optional[bool], str]:
    """比较手机当前 BL 位与目标固件 BL 位，判断是否允许刷入。"""
    if device_bl_dec is None or target_bl_dec is None:
        return None, "无法自动比对 BL 位，请人工核对倒数第 5 位。"
    if device_bl_dec <= target_bl_dec:
        relation = "一致" if device_bl_dec == target_bl_dec else "低于目标"
        return (
            True,
            f"BL 校验通过：手机当前 BL 位 {device_bl_bit}({device_bl_dec}) {relation} 目标 BL 位 {target_bl_bit}({target_bl_dec})，可安全刷入。",
        )
    return (
        False,
        f"BL 防回滚警告：手机当前 BL 位 {device_bl_bit}({device_bl_dec}) 高于目标 BL 位 {target_bl_bit}({target_bl_dec})！三星禁止降级 BL，刷入必报 SW REV CHECK FAIL。",
    )


def parse_firmware_versions(output: str) -> List[FirmwareVersionInfo]:
    """解析 samloader check-update / check-update -a 输出的固件版本列表。"""
    versions: List[FirmwareVersionInfo] = []
    seen = set()
    for raw_line in (output or "").splitlines():
        line = strip_ansi(raw_line).strip()
        if not VERSION_LINE_RE.match(line):
            continue
        if line in seen:
            continue
        seen.add(line)
        parts = line.split("/")
        pda, csc, cp = parts[0], parts[1], parts[2]
        bl_bit, bl_dec = parse_bl_bit(pda)
        versions.append(
            FirmwareVersionInfo(
                full_version=line,
                pda=pda,
                csc=csc,
                cp=cp,
                bl_bit=bl_bit,
                bl_decimal=bl_dec,
                is_latest=(len(versions) == 0),
            )
        )
    return versions


def find_firmware_files(folder: Path, use_home_csc: bool) -> FirmwareFiles:
    """在指定目录（含单层子目录）查找 BL/AP/CP/CSC(或 HOME_CSC) 刷机包。"""
    result = FirmwareFiles()
    if not folder.exists() or not folder.is_dir():
        return result

    candidates: List[Path] = []
    for pattern in ("*.tar.md5", "*.tar"):
        candidates.extend(sorted(folder.glob(pattern)))
    if not candidates:
        for child in sorted(folder.iterdir()):
            if child.is_dir():
                for pattern in ("*.tar.md5", "*.tar"):
                    candidates.extend(sorted(child.glob(pattern)))

    for path in candidates:
        upper = path.name.upper()
        if upper.startswith("BL_") and result.bl is None:
            result.bl = path
        elif upper.startswith("AP_") and result.ap is None:
            result.ap = path
        elif upper.startswith("CP_") and result.cp is None:
            result.cp = path
        elif use_home_csc and upper.startswith("HOME_CSC_") and result.csc is None:
            result.csc = path
        elif (not use_home_csc) and upper.startswith("CSC_") and result.csc is None:
            result.csc = path

    return result


def strip_ansi(text: str) -> str:
    return ANSI_ESCAPE_RE.sub("", text or "")


def parse_detect_json(output: str) -> Optional[dict]:
    """尝试解析 samloader detect --json 输出。"""
    cleaned = strip_ansi(output).strip()
    if not cleaned:
        return None
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        return json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        return None


def extract_detect_device_info(info: Optional[dict]) -> tuple[str, str]:
    """兼容 samloader 不同版本 detect --json 字段，返回 (型号, 序列号或端口)。"""
    if not isinstance(info, dict):
        return "", ""
    model = str(info.get("modelName") or info.get("model") or info.get("product") or "").strip()
    detail = str(info.get("serialNumber") or info.get("port") or info.get("path") or "").strip()
    return model, detail


def explain_samloader_flash_line(line: str) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """将 samloader flash 输出行映射为 (阶段标识, 中文状态提示, 可选一次性说明日志)。"""
    text = (line or "").strip()
    lower = text.lower()
    if not text or lower.startswith("error"):
        return None, None, None
    if "initializing protocol" in lower:
        return "handshake", "正在与手机挖煤模式握手...", None
    if "protocol initialization successful" in lower:
        return "handshake", "挖煤握手成功，正在建立刷机通道...", None
    if "beginning session" in lower or "take up to 2 minutes" in lower:
        return "handshake", "正在建立刷机会话（部分机型等待响应需 1~2 分钟，属正常现象）", None
    if "session begun" in lower:
        return "pit", "刷机会话已建立，准备写入分区表...", None
    if "flashing pit" in lower:
        return "pit", "正在写入 PIT 分区表...", None
    if "pit flash successful" in lower:
        return "pit", "PIT 分区表写入成功，正在读取设备分区信息...", None
    if "downloading device's pit" in lower:
        return "flashing", "正在核对设备分区表并开始刷入系统分区...", None
    if "skipping orphan file" in lower:
        note = (
            "[说明] 跳过官方固件包内 meta-data / fota.zip 等非分区元数据属于完全正常现象（Odin 同样如此）；"
            "接下来将依次写入系统大分区（AP 中的 super.img 约 8~9 GB，耗时约 2~5 分钟），"
            "可同步查看手机屏幕进度条，全程切勿拔线。"
        )
        return "flashing", "已自动跳过官方包元数据，正在刷入系统分区...", note
    if "ending session" in lower or "rebooting" in lower:
        return "finishing", "分区写入完成，正在结束会话并重启手机...", None
    if any(k in lower for k in ("flashing ", "uploading ", "sending ")):
        return "flashing", f"正在刷入：{text}", None
    return None, None, None


def inspect_windows_samsung_drivers() -> DriverCheckResult:
    """通过 Windows CIM 查询当前已连接的三星 USB/Modem/ADB 设备与驱动状态。"""
    res = DriverCheckResult()
    if os.name != "nt":
        res.raw_error = "仅支持 Windows 系统检测驱动"
        return res

    ps_script = (
        "$items = Get-CimInstance Win32_PnPEntity | Where-Object { "
        "$_.Name -match 'SAMSUNG|Samsung|Android ADB|ADB Interface|Composite ADB|MTP USB|Mobile USB Modem|Gadget Serial' "
        "} | Select-Object Name, Status, PNPClass; "
        "if ($items) { $items | ConvertTo-Json -Compress } else { '[]' }"
    )
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            creationflags=creationflags,
        )
        raw = (completed.stdout or "").strip()
        if not raw:
            return res
        data = json.loads(raw)
        if isinstance(data, dict):
            data = [data]
        for entry in data:
            name = str(entry.get("Name") or "").strip()
            status = str(entry.get("Status") or "").strip()
            pnp_class = str(entry.get("PNPClass") or "").strip()
            if not name:
                continue
            label = f"{name} [{status or 'Unknown'}]"
            upper = name.upper()
            if status and status.upper() != "OK":
                res.problem_devices.append(label)
            if "MODEM" in upper or "COM" in upper or pnp_class.upper() in ("MODEM", "PORTS"):
                res.modem_ports.append(label)
            elif "ADB" in upper:
                res.adb_interfaces.append(label)
            if "SAMSUNG" in upper:
                res.samsung_devices.append(label)
    except Exception as exc:
        res.raw_error = str(exc)
    return res


class SubprocessRunner:
    """受控执行外部 CLI 子进程，支持实时日志流、百分比进度与取消。"""

    def __init__(self, exe_path: Path) -> None:
        self.exe_path = exe_path
        self._lock = threading.Lock()
        self._current_proc: Optional[subprocess.Popen[bytes]] = None
        self._cancelled = False

    def reset_cancel(self) -> None:
        with self._lock:
            self._cancelled = False

    @property
    def is_cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    @property
    def current_pid(self) -> Optional[int]:
        with self._lock:
            proc = self._current_proc
            if proc is not None and proc.poll() is None:
                return proc.pid
            return None

    def cancel(self) -> bool:
        """终止当前正在执行的子进程。"""
        with self._lock:
            self._cancelled = True
            proc = self._current_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                return True
            except OSError:
                return False
        return False

    def run(
        self,
        args: Sequence[str],
        on_line: Optional[Callable[[str, bool], None]] = None,
        on_progress: Optional[Callable[[Optional[float]], None]] = None,
        cwd: Optional[Path] = None,
        timeout: Optional[float] = None,
    ) -> tuple[int, str]:
        """执行命令并返回 (退出码, 完整输出文本)。"""
        cmd = [str(self.exe_path), *args]
        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        env = os.environ.copy()
        env["NO_COLOR"] = "1"
        env["CLICOLOR"] = "0"

        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=str(cwd) if cwd else None,
            env=env,
            creationflags=creationflags,
        )
        with self._lock:
            self._current_proc = proc

        timer: Optional[threading.Timer] = None
        if timeout is not None:
            timer = threading.Timer(timeout, proc.kill)
            timer.daemon = True
            timer.start()

        collected_lines: List[str] = []
        buffer = bytearray()
        # 兼容 Windows 的 \r\n 及 adb shell 的 \r\r\n 换行，同时保留裸 \r 进度条覆盖行为
        pending_cr_text: Optional[str] = None
        saw_cr = False

        def emit_line(text: str, is_cr: bool) -> None:
            if not text:
                return
            if not is_cr:
                collected_lines.append(text)
            if on_line:
                on_line(text, is_cr)
            if on_progress:
                m = PERCENT_RE.search(text)
                if m:
                    try:
                        pct = max(0.0, min(100.0, float(m.group(1))))
                        on_progress(pct)
                    except ValueError:
                        pass

        try:
            assert proc.stdout is not None
            while True:
                chunk = proc.stdout.read(256)
                if not chunk:
                    break
                for byte in chunk:
                    if saw_cr:
                        if byte == 13:
                            continue
                        saw_cr = False
                        cr_text = pending_cr_text or ""
                        pending_cr_text = None
                        if byte == 10:
                            emit_line(cr_text, is_cr=False)
                            continue
                        emit_line(cr_text, is_cr=True)

                    if byte == 13:
                        pending_cr_text = strip_ansi(buffer.decode("utf-8", errors="replace")).strip()
                        buffer.clear()
                        saw_cr = True
                    elif byte == 10:
                        text = strip_ansi(buffer.decode("utf-8", errors="replace")).strip()
                        buffer.clear()
                        emit_line(text, is_cr=False)
                    else:
                        buffer.append(byte)

            if saw_cr and pending_cr_text:
                emit_line(pending_cr_text, is_cr=False)
            if buffer:
                tail = strip_ansi(buffer.decode("utf-8", errors="replace")).strip()
                emit_line(tail, is_cr=False)

            returncode = proc.wait()
            return returncode, "\n".join(collected_lines)
        finally:
            if timer:
                timer.cancel()
            with self._lock:
                if self._current_proc is proc:
                    self._current_proc = None


SamloaderRunner = SubprocessRunner


class AdbClient:
    """封装常用 ADB 设备读机、电量检测、Shizuku 激活与免 Root 工具箱操作。"""

    SHIZUKU_PKG = "moe.shizuku.privileged.api"
    SHIZUKU_START_SH = "/sdcard/Android/data/moe.shizuku.privileged.api/start.sh"

    def __init__(self, adb_exe: Path) -> None:
        self.runner = SubprocessRunner(adb_exe)

    def cancel(self) -> bool:
        return self.runner.cancel()

    def reset_cancel(self) -> None:
        self.runner.reset_cancel()

    @property
    def is_cancelled(self) -> bool:
        return self.runner.is_cancelled

    def run(
        self,
        args: Sequence[str],
        on_line: Optional[Callable[[str, bool], None]] = None,
        timeout: Optional[float] = 30,
    ) -> tuple[int, str]:
        return self.runner.run(args, on_line=on_line, timeout=timeout)

    def list_devices(self) -> List[tuple[str, str]]:
        """返回 [(serial, state), ...]。"""
        code, out = self.run(["devices"], timeout=15)
        if code != 0:
            return []
        devices: List[tuple[str, str]] = []
        for line in out.splitlines():
            s = line.strip()
            if not s or s.startswith("List of devices") or s.startswith("*"):
                continue
            parts = s.split()
            if len(parts) >= 2:
                devices.append((parts[0], parts[1]))
        return devices

    def _getprop(self, serial: str, prop: str) -> str:
        code, out = self.run(["-s", serial, "shell", "getprop", prop], timeout=10)
        if code != 0:
            return ""
        return out.strip().splitlines()[-1].strip() if out.strip() else ""

    def _read_battery_level(self, serial: str) -> Optional[int]:
        code, out = self.run(["-s", serial, "shell", "dumpsys", "battery"], timeout=10)
        if code != 0:
            return None
        m = BATTERY_LEVEL_RE.search(out)
        if not m:
            return None
        try:
            return int(m.group(1))
        except ValueError:
            return None

    def read_device_info(self) -> tuple[Optional[AdbDeviceInfo], str]:
        """读取已连接的开机三星设备信息（型号、版本号、BL 位、CSC、电量）。"""
        devices = self.list_devices()
        if not devices:
            return None, "未检测到 ADB 设备（请确认手机已开机、开启「USB 调试」并插稳数据线）"

        unauthorized = [d for d in devices if d[1] == "unauthorized"]
        online = [d for d in devices if d[1] == "device"]
        if not online:
            if unauthorized:
                return (
                    AdbDeviceInfo(serial=unauthorized[0][0], state="unauthorized"),
                    "已检测到手机但未授权 USB 调试！请解锁手机屏幕并点击弹窗上的「允许 USB 调试」。",
                )
            return None, f"检测到设备但状态异常：{devices[0][0]} ({devices[0][1]})"

        serial = online[0][0]
        model = self._getprop(serial, "ro.product.model")
        android_ver = self._getprop(serial, "ro.build.version.release")
        pda = self._getprop(serial, "ro.build.PDA") or self._getprop(serial, "ro.build.display.id")
        bootloader = self._getprop(serial, "ro.bootloader")
        active_csc = (
            self._getprop(serial, "ro.csc.sales_code")
            or self._getprop(serial, "persist.omc.sales_code")
            or self._getprop(serial, "ril.sales_code")
        )
        orig_csc = (
            self._getprop(serial, "ro.boot.carrierid")
            or self._getprop(serial, "ro.csc.omcnw_code")
        )
        patch = self._getprop(serial, "ro.build.version.security_patch")
        _, kernel_out = self.run(["-s", serial, "shell", "uname", "-r"], timeout=10)
        kernel = kernel_out.strip().splitlines()[-1].strip() if kernel_out.strip() else ""
        battery = self._read_battery_level(serial)

        bl_source = bootloader or pda
        bl_bit, bl_dec = parse_bl_bit(bl_source)

        info = AdbDeviceInfo(
            serial=serial,
            state="device",
            model=model,
            android_version=android_ver,
            pda=pda,
            bootloader=bootloader,
            bl_bit=bl_bit,
            bl_decimal=bl_dec,
            active_csc=active_csc,
            original_csc=orig_csc,
            security_patch=patch,
            kernel=kernel,
            battery_level=battery,
        )
        return info, info.summary_line()

    def check_shizuku_status(self, serial: str) -> tuple[bool, bool, str]:
        """检查手机是否已安装 Shizuku 以及服务是否正在运行。"""
        code_pkg, out_pkg = self.run(["-s", serial, "shell", "pm", "path", self.SHIZUKU_PKG], timeout=10)
        installed = code_pkg == 0 and "package:" in out_pkg
        if not installed:
            return False, False, "未在手机上检测到 Shizuku App（请先在手机安装 Shizuku）"

        _, out_ps = self.run(["-s", serial, "shell", "pidof", "shizuku_server"], timeout=10)
        running = bool(out_ps.strip())
        if not running:
            _, out_ps2 = self.run(["-s", serial, "shell", "ps -A | grep shizuku_server"], timeout=10)
            running = "shizuku_server" in out_ps2

        if running:
            return True, True, "Shizuku 已安装且正在运行（免 Root 系统级权限已就绪）"
        return True, False, "Shizuku 已安装，但服务尚未启动（可点击「一键激活 Shizuku」）"

    def activate_shizuku(
        self,
        serial: str,
        on_line: Optional[Callable[[str, bool], None]] = None,
    ) -> tuple[bool, str]:
        """通过官方 ADB 方式一键激活 Shizuku 服务。"""
        installed, running, msg = self.check_shizuku_status(serial)
        if not installed:
            return False, msg
        if running:
            return True, msg

        code_test, _ = self.run(["-s", serial, "shell", "test", "-f", self.SHIZUKU_START_SH], timeout=10)
        if code_test == 0:
            code, out = self.run(
                ["-s", serial, "shell", "sh", self.SHIZUKU_START_SH],
                on_line=on_line,
                timeout=25,
            )
            if code == 0 or "shizuku_starter exit with 0" in out:
                _, now_running, status_msg = self.check_shizuku_status(serial)
                return now_running or code == 0, status_msg
            return False, f"执行 start.sh 失败（退出码 {code}），请先在手机上打开一次 Shizuku 后重试。"

        _, out_pkg = self.run(["-s", serial, "shell", "pm", "path", self.SHIZUKU_PKG], timeout=10)
        apk_path = ""
        for line in out_pkg.splitlines():
            if line.strip().startswith("package:"):
                apk_path = line.strip().replace("package:", "", 1)
                break

        if apk_path:
            base_dir = apk_path.rsplit("/", 1)[0]
            for abi in ("arm64", "arm"):
                so_path = f"{base_dir}/lib/{abi}/libshizuku.so"
                c_so, _ = self.run(["-s", serial, "shell", "test", "-f", so_path], timeout=10)
                if c_so == 0:
                    code, out = self.run(["-s", serial, "shell", so_path], on_line=on_line, timeout=25)
                    if code == 0 or "exit with 0" in out:
                        _, now_running, status_msg = self.check_shizuku_status(serial)
                        return now_running or code == 0, status_msg

        return (
            False,
            "未找到 start.sh。请先在手机上打开一次 Shizuku App（让它生成启动脚本），再点「一键激活 Shizuku」。",
        )
