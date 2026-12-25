# -*- coding: utf-8 -*-
"""三星美版 U1 一键刷机工具核心逻辑模块。

封装 topjohnwu/samloader-rs CLI，提供型号规范化、版本号与 BL 位解析、
固件包文件检索以及带实时进度流的子进程执行能力。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Sequence


ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
PERCENT_RE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%")
VERSION_LINE_RE = re.compile(r"^[A-Z0-9]+/[A-Z0-9]+/[A-Z0-9]+(?:/[A-Z0-9]+)?$")
MODEL_CORE_RE = re.compile(r"^(?:SM-)?([A-Z]\d{3,4})([A-Z0-9]{0,3})$")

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


def app_base_dir() -> Path:
    """返回应用所在目录（打包后为 exe 所在目录，源码运行为脚本目录）。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def locate_samloader_exe() -> Optional[Path]:
    """查找内置或同目录下的 samloader.exe。"""
    candidates: List[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "bin" / "samloader.exe")
        candidates.append(Path(meipass) / "samloader.exe")

    base = app_base_dir()
    candidates.append(base / "bin" / "samloader.exe")
    candidates.append(base / "samloader.exe")

    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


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


def parse_bl_bit(pda: str) -> tuple[str, Optional[int]]:
    """从三星 PDA 版本号中提取 Bootloader 二进制位（倒数第 5 位）。"""
    pda_clean = (pda or "").strip().upper()
    if len(pda_clean) < 5:
        return "", None
    bit_char = pda_clean[-5]
    if bit_char.isdigit():
        return bit_char, int(bit_char)
    if "A" <= bit_char <= "Z":
        return bit_char, 10 + (ord(bit_char) - ord("A"))
    return bit_char, None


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
    # 如果根目录没有，再检查一层子目录（兼容 samloader 默认目录结构）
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


class SamloaderRunner:
    """受控执行 samloader.exe 子进程，支持实时日志流、百分比进度与取消。"""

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
    ) -> tuple[int, str]:
        """执行命令并返回 (退出码, 完整输出文本)。

        on_line(text, is_carriage_update):
            is_carriage_update=True 表示 \\r 原地进度刷新，界面可覆盖末行而不刷屏。
        """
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
            with self._lock:
                if self._current_proc is proc:
                    self._current_proc = None
