# -*- coding: utf-8 -*-
"""三星美版 U1 一键刷机工具核心逻辑模块。

封装 topjohnwu/samloader-rs CLI 与 Android Platform Tools (ADB)，
提供型号规范化、版本号与 BL 位解析、Windows 三星驱动/端口检测、
ADB 自动读机与 BL 防降级比对、Shizuku 一键激活及免 Root ADB 工具能力。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Sequence


ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
PERCENT_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%")
VERSION_LINE_RE = re.compile(r"^[A-Z0-9]+/[A-Z0-9]+/[A-Z0-9]+(?:/[A-Z0-9]+)?$")
MODEL_CORE_RE = re.compile(r"^(?:SM-)?([A-Z]\d{3,4})([A-Z0-9]{0,3})$")
SAMSUNG_BUILD_TAIL_RE = re.compile(r"([A-Z]\d{3,4}[A-Z0-9]{7,12})$")

COMMON_U1_CSCS: List[str] = [
    "XAA",  # 美版公开无锁（最常用）
    "TMB",  # T-Mobile
    "ATT",  # AT&T
    "VZW",  # Verizon
    "CHA",  # Spectrum Mobile
    "XAR",  # Cellular South
    "AIO",  # Cricket
    "TMK",  # MetroPCS
]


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
            csc_text = f"{csc_text} (原厂 {self.original_csc})"
        parts = [
            f"型号: {self.model or '未知'}",
            f"Android {self.android_version or '?'}",
            f"当前版本: {self.pda or self.bootloader or '未知'}",
            f"当前 BL 位: {self.bl_display}",
            f"CSC: {csc_text}",
        ]
        return "  |  ".join(parts)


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


def app_base_dir() -> Path:
    """返回应用所在目录（打包后为 exe 所在目录，源码运行为脚本目录）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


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
            "硬件或分区可能与美版 U1 不兼容！切勿给非北美版机器强刷 U1。"
        ),
    )


def parse_bl_bit(version_str: str) -> tuple[str, Optional[int]]:
    """从三星 PDA / Bootloader / 编译编号中提取 Bootloader 二进制位（倒数第 5 位）。"""
    clean = (version_str or "").strip().upper()
    if "." in clean:
        # 兼容 Android 编译编号如 BP2A.250605.031.A3.F936USQSAIZK1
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
    """比较手机当前 BL 位与目标固件 BL 位，判断是否允许刷入。

    返回 (can_flash, message)：
        True  - 可安全刷入（当前 BL <= 目标 BL）
        False - 禁止刷入（当前 BL > 目标 BL，会触发防回滚）
        None  - 缺少任一方 BL 信息无法自动判断
    """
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

        try:
            assert proc.stdout is not None
            while True:
                chunk = proc.stdout.read(256)
                if not chunk:
                    break
                for byte in chunk:
                    if byte in (10, 13):  # \n or \r
                        is_cr = byte == 13
                        text = strip_ansi(buffer.decode("utf-8", errors="replace")).strip()
                        buffer.clear()
                        if text:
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
                    else:
                        buffer.append(byte)

            if buffer:
                tail = strip_ansi(buffer.decode("utf-8", errors="replace")).strip()
                if tail:
                    collected_lines.append(tail)
                    if on_line:
                        on_line(tail, False)

            returncode = proc.wait()
            return returncode, "\n".join(collected_lines)
        finally:
            if timer:
                timer.cancel()
            with self._lock:
                if self._current_proc is proc:
                    self._current_proc = None


# 兼容别名
SamloaderRunner = SubprocessRunner


class AdbClient:
    """封装常用 ADB 设备读机、Shizuku 激活与免 Root 工具箱操作。"""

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
        """返回 [(serial, state), ...]，例如 [('R5CT...', 'device')]。"""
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

    def read_device_info(self) -> tuple[Optional[AdbDeviceInfo], str]:
        """读取已连接的开机三星设备信息（型号、版本号、BL 位、CSC 等）。"""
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

        # 检查官方 start.sh 是否已生成；若尚未生成则先拉起一次 Shizuku App 或回退执行 libshizuku.so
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

        # 回退方案：查找安装包内自带的 libshizuku.so 直接执行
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
