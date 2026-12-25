# -*- coding: utf-8 -*-
"""三星美版 U1 一键刷机、无损更新与安全救砖工具（Windows GUI v1.2.0）。"""

from __future__ import annotations

import ctypes
import os
import queue
import shlex
import threading
import time
import tkinter as tk
import webbrowser
from collections import deque
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Callable, List, Optional

from core import (
    CSC_PRESETS,
    GREATER_CHINA_OPTIONS,
    NORTH_AMERICA_CSCS,
    NORTH_AMERICA_FAMILY,
    SAMSUNG_USB_DRIVER_URL,
    AdbClient,
    AdbDeviceInfo,
    BackupDeviceProfile,
    DailyFileLogger,
    FirmwareFiles,
    FirmwareVersionInfo,
    SamloaderRunner,
    app_base_dir,
    backup_dir,
    calculate_dir_size_bytes,
    clear_firmware_cache,
    compare_bl_levels,
    evaluate_flash_safety,
    explain_samloader_flash_line,
    extract_csc_code,
    extract_detect_device_info,
    find_firmware_files,
    format_bytes,
    format_duration,
    format_speed,
    get_process_io_bytes,
    inspect_windows_samsung_drivers,
    load_backup_profile,
    locate_adb_exe,
    locate_app_icon,
    locate_samloader_exe,
    logs_dir,
    normalize_greater_china_model,
    normalize_model,
    parse_detect_json,
    parse_firmware_versions,
    save_backup_profile,
    scan_download_progress,
    split_samsung_model,
    update_profile_pit_path,
    validate_hardware_compatibility,
)


APP_TITLE = "三星美版 U1 / 国行·港版·台版一键刷机与救砖工具 (SamsungU1Flasher)"
APP_VERSION = "v1.4.0"

COLOR_BG = "#F3F6FA"
COLOR_CARD = "#FFFFFF"
COLOR_BORDER = "#DCE3EE"
COLOR_PRIMARY = "#1428A0"
COLOR_PRIMARY_HOVER = "#1E3AC8"
COLOR_CN = "#4F46E5"
COLOR_CN_HOVER = "#4338CA"
COLOR_UPDATE = "#0F766E"
COLOR_UPDATE_HOVER = "#115E59"
COLOR_RESTORE = "#B45309"
COLOR_RESTORE_HOVER = "#92400E"
COLOR_SUCCESS = "#0F766E"
COLOR_SUCCESS_BG = "#ECFDF5"
COLOR_WARN_BG = "#FFF7ED"
COLOR_WARN_FG = "#9A3412"
COLOR_DANGER = "#B91C1C"
COLOR_DANGER_BG = "#FEF2F2"
COLOR_TEXT = "#0F172A"
COLOR_MUTED = "#475569"
COLOR_LOG_BG = "#0F172A"
COLOR_LOG_FG = "#E2E8F0"


def enable_windows_dpi_awareness() -> None:
    """开启 Windows 高 DPI 缩放，防止高分屏字体发虚。"""
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


class SamsungU1FlasherApp:
    """主桌面窗口应用。"""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(f"{APP_TITLE} {APP_VERSION}")
        self._apply_dpi_aware_geometry()
        self.root.configure(bg=COLOR_BG)
        icon_path = locate_app_icon()
        if icon_path:
            try:
                self.root.iconbitmap(str(icon_path))
            except Exception:
                pass

        self.ui_queue: queue.Queue[Callable[[], None]] = queue.Queue()
        self.file_logger = DailyFileLogger()
        self.samloader_exe = locate_samloader_exe()
        self.adb_exe = locate_adb_exe()
        self.runner = SamloaderRunner(self.samloader_exe) if self.samloader_exe else None
        self.adb = AdbClient(self.adb_exe) if self.adb_exe else None

        self.busy = False
        self.flashing_now = False
        self.versions: List[FirmwareVersionInfo] = []
        self.connected_adb_info: Optional[AdbDeviceInfo] = None
        self.backup_profile: Optional[BackupDeviceProfile] = load_backup_profile()
        self._last_line_was_cr = False

        # 表单变量
        self.var_model_input = tk.StringVar(value=self.backup_profile.model if self.backup_profile else "SM-F936U")
        self.var_auto_u1 = tk.BooleanVar(value=True)
        self.var_csc = tk.StringVar(value=CSC_PRESETS[0])
        self.var_list_all = tk.BooleanVar(value=False)
        self.var_selected_version = tk.StringVar(value="")
        self.var_csc_mode = tk.StringVar(value="csc")  # csc | home_csc（用于仅下载/本地直刷）
        self.var_verify_md5 = tk.BooleanVar(value=True)
        self.var_auto_reboot = tk.BooleanVar(value=True)
        self.var_force_redownload = tk.BooleanVar(value=False)
        self.var_usb_backend = tk.StringVar(value="vcom")
        self.var_threads = tk.StringVar(value="8")
        self.var_save_root = tk.StringVar(value=str(app_base_dir() / "firmware"))
        self.var_cache_size = tk.StringVar(value="缓存：计算中...")
        self.var_status = tk.StringVar(value="就绪：建议先点「一键全面检测」自动保存原机档案，再一键刷入 U1")
        self.var_device_badge = tk.StringVar(value="设备状态：未检测")

        # 连接与档案展示变量
        self.var_driver_summary = tk.StringVar(value="驱动 / 端口：尚未检测")
        self.var_adb_summary = tk.StringVar(value="开机 ADB：尚未读取（开机开 USB 调试插线后自动读取型号、BL 位、电量并存档）")
        self.var_backup_summary = tk.StringVar(value="")

        # 免 Root & 改 CSC 工具箱变量
        self.var_shizuku_status = tk.StringVar(value="Shizuku 状态：尚未检测（需先在手机安装 Shizuku App 并打开 USB 调试）")
        self.var_change_csc_code = tk.StringVar(value=CSC_PRESETS[0])
        self.var_pkg_name = tk.StringVar(value="")
        self.var_custom_adb = tk.StringVar(value="getprop ro.csc.sales_code")

        self.interactive_widgets: List[tk.Widget] = []

        self._setup_styles()
        self._build_ui()
        self._bind_events()
        self._refresh_backup_label()
        self._refresh_cache_size_async()
        self._update_model_preview()
        self._check_kernels_on_start()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(50, self._drain_ui_queue)

    def _apply_dpi_aware_geometry(self) -> None:
        """按 Windows 实际 DPI 缩放计算窗口宽高并限制在屏幕可见区内，避免高分屏裁切按钮与底部日志区。"""
        try:
            dpi_scale = max(1.0, float(self.root.winfo_fpixels("1i")) / 96.0)
        except Exception:
            dpi_scale = 1.0
        sw = max(800, self.root.winfo_screenwidth())
        sh = max(600, self.root.winfo_screenheight())
        win_w = min(int(1080 * dpi_scale), max(800, sw - 60))
        win_h = min(int(920 * dpi_scale), max(600, sh - 80))
        pos_x = max(16, (sw - win_w) // 2)
        pos_y = max(8, (sh - win_h) // 2)
        self.root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.root.minsize(min(int(940 * dpi_scale), max(760, sw - 80)), min(int(760 * dpi_scale), max(560, sh - 100)))

    def _setup_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass

        default_font = ("Microsoft YaHei UI", 9)
        bold_font = ("Microsoft YaHei UI", 9, "bold")
        style.configure(".", font=default_font, background=COLOR_BG, foreground=COLOR_TEXT)
        style.configure("TNotebook", background=COLOR_BG, borderwidth=0)
        style.configure("TNotebook.Tab", font=bold_font, padding=(14, 6))
        style.configure("Tab.TFrame", background=COLOR_BG)
        style.configure("Card.TFrame", background=COLOR_CARD)
        style.configure("Card.TLabel", background=COLOR_CARD, foreground=COLOR_TEXT)
        style.configure("CardMuted.TLabel", background=COLOR_CARD, foreground=COLOR_MUTED)
        style.configure("CardTitle.TLabel", background=COLOR_CARD, foreground=COLOR_PRIMARY, font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("Card.TCheckbutton", background=COLOR_CARD, foreground=COLOR_TEXT)
        style.configure("Card.TRadiobutton", background=COLOR_CARD, foreground=COLOR_TEXT)
        style.configure("Action.TButton", font=bold_font, padding=(10, 5))
        style.configure("TProgressbar", thickness=13)

    def _register(self, widget: tk.Widget) -> tk.Widget:
        self.interactive_widgets.append(widget)
        return widget

    def _build_ui(self) -> None:
        # 顶部标题栏
        header = tk.Frame(self.root, bg=COLOR_PRIMARY)
        header.pack(fill="x")

        tk.Label(
            header,
            text="三星美版 U1 一键刷机工具",
            bg=COLOR_PRIMARY,
            fg="#FFFFFF",
            font=("Microsoft YaHei UI", 13, "bold"),
        ).pack(side="left", padx=16, pady=10)

        tk.Label(
            header,
            text=f"{APP_VERSION}  |  美版 U1 / 国行·港版·台版 / 无损更新 / 还原救砖  |  6 道防变砖安全闸",
            bg=COLOR_PRIMARY,
            fg="#CBD5E1",
            font=("Microsoft YaHei UI", 9),
        ).pack(side="left", padx=(6, 0), pady=12)

        self.lbl_device_badge = tk.Label(
            header,
            textvariable=self.var_device_badge,
            bg="#1E3A8A",
            fg="#E2E8F0",
            font=("Microsoft YaHei UI", 9),
            padx=10,
            pady=4,
        )
        self.lbl_device_badge.pack(side="right", padx=14, pady=10)

        main = tk.Frame(self.root, bg=COLOR_BG)
        main.pack(fill="both", expand=True, padx=12, pady=10)

        self.notebook = ttk.Notebook(main)
        self.notebook.pack(fill="x")

        tab_flash = ttk.Frame(self.notebook, style="Tab.TFrame", padding=(0, 8, 0, 0))
        tab_adb = ttk.Frame(self.notebook, style="Tab.TFrame", padding=(0, 8, 0, 0))
        self.notebook.add(tab_flash, text="  一键刷 U1 / 更新 / 还原救砖  ")
        self.notebook.add(tab_adb, text="  免 Root 工具箱 (Shizuku / 改 CSC / ADB)  ")

        self._build_flash_tab(tab_flash)
        self._build_adb_tab(tab_adb)

        # 中间状态与进度条
        status_bar = tk.Frame(main, bg=COLOR_BG)
        status_bar.pack(fill="x", pady=(8, 6))

        top_status = tk.Frame(status_bar, bg=COLOR_BG)
        top_status.pack(fill="x", pady=(0, 4))

        tk.Label(
            top_status,
            textvariable=self.var_status,
            bg=COLOR_BG,
            fg=COLOR_TEXT,
            font=("Microsoft YaHei UI", 9, "bold"),
            anchor="w",
        ).pack(side="left", fill="x", expand=True)

        self.btn_stop = tk.Button(
            top_status,
            text="停止任务",
            bg="#E2E8F0",
            fg=COLOR_DANGER,
            relief="flat",
            font=("Microsoft YaHei UI", 9, "bold"),
            padx=12,
            pady=2,
            state="disabled",
            command=self._on_stop_task,
        )
        self.btn_stop.pack(side="right")

        self.progress = ttk.Progressbar(status_bar, mode="determinate", maximum=100)
        self.progress.pack(fill="x")

        # 底部统一实时日志
        log_card = self._make_card(main, "运行日志（实时输出）", expand=True)
        log_tools = ttk.Frame(log_card, style="Card.TFrame")
        log_tools.pack(fill="x", pady=(2, 4))
        ttk.Label(
            log_tools,
            text="驱动/ADB 读机、6 道防变砖校验、原机存档、Shizuku 激活、固件下载及刷写详情统一记录在下方：",
            style="CardMuted.TLabel",
        ).pack(side="left")
        ttk.Button(log_tools, text="清空日志", command=self._clear_log).pack(side="right", padx=(4, 0))
        ttk.Button(log_tools, text="复制日志", command=self._copy_log).pack(side="right", padx=(4, 0))
        ttk.Button(log_tools, text="打开日志目录", command=self._on_open_logs_dir).pack(side="right")

        log_wrap = tk.Frame(log_card, bg=COLOR_LOG_BG)
        log_wrap.pack(fill="both", expand=True)

        self.txt_log = tk.Text(
            log_wrap,
            bg=COLOR_LOG_BG,
            fg=COLOR_LOG_FG,
            insertbackground="#FFFFFF",
            font=("Consolas", 9),
            relief="flat",
            wrap="word",
            state="disabled",
            padx=10,
            pady=8,
            height=10,
        )
        scroll = ttk.Scrollbar(log_wrap, orient="vertical", command=self.txt_log.yview)
        self.txt_log.configure(yscrollcommand=scroll.set)
        self.txt_log.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    def _build_flash_tab(self, parent: ttk.Frame) -> None:
        # 卡片 1：手机连接检测 + 原机档案 + PIT 备份
        card_conn = self._make_card(parent, "1. 手机连接检测、原机档案与防变砖备份")
        conn_btns = ttk.Frame(card_conn, style="Card.TFrame")
        conn_btns.pack(fill="x", pady=(5, 4))

        self._register(
            ttk.Button(conn_btns, text="一键全面检测 (驱动+ADB+挖煤)", style="Action.TButton", command=self._on_full_connection_check)
        ).pack(side="left", padx=(0, 6))
        self._register(
            ttk.Button(conn_btns, text="ADB 读机并存档", command=self._on_adb_read_device)
        ).pack(side="left", padx=(0, 6))
        self._register(
            ttk.Button(conn_btns, text="ADB 进挖煤", command=lambda: self._on_adb_reboot("download"))
        ).pack(side="left", padx=(0, 6))
        self._register(
            ttk.Button(conn_btns, text="检测挖煤设备", command=self._on_detect_download_mode)
        ).pack(side="left", padx=(0, 6))
        self._register(
            ttk.Button(conn_btns, text="备份本机 PIT (挖煤)", command=self._on_dump_pit)
        ).pack(side="left", padx=(0, 6))
        self._register(
            ttk.Button(conn_btns, text="更新原机档案", command=self._on_force_save_profile)
        ).pack(side="left", padx=(0, 6))
        ttk.Button(conn_btns, text="三星 USB 驱动", command=self._on_open_driver_page).pack(side="right")

        tk.Label(card_conn, textvariable=self.var_driver_summary, bg=COLOR_CARD, fg=COLOR_MUTED, font=("Microsoft YaHei UI", 8), anchor="w").pack(fill="x")
        tk.Label(card_conn, textvariable=self.var_adb_summary, bg=COLOR_CARD, fg=COLOR_TEXT, font=("Consolas", 9), anchor="w").pack(fill="x", pady=(1, 0))
        self.lbl_backup = tk.Label(
            card_conn,
            textvariable=self.var_backup_summary,
            bg=COLOR_SUCCESS_BG,
            fg=COLOR_SUCCESS,
            font=("Microsoft YaHei UI", 8, "bold"),
            anchor="w",
            padx=8,
            pady=3,
        )
        self.lbl_backup.pack(fill="x", pady=(4, 0))

        # 卡片 2：型号与目标固件
        card_fw = self._make_card(parent, "2. 机型与目标固件（支持自动 BL 防回滚比对）")
        row1 = ttk.Frame(card_fw, style="Card.TFrame")
        row1.pack(fill="x", pady=(5, 3))

        ttk.Label(row1, text="输入型号：", style="Card.TLabel").pack(side="left")
        self.entry_model = ttk.Entry(row1, textvariable=self.var_model_input, width=16, font=("Consolas", 10, "bold"))
        self._register(self.entry_model).pack(side="left", padx=(4, 10))

        ttk.Label(row1, text="区域 CSC：", style="Card.TLabel").pack(side="left")
        self.combo_csc = ttk.Combobox(row1, textvariable=self.var_csc, values=CSC_PRESETS, width=18, font=("Microsoft YaHei UI", 9))
        self._register(self.combo_csc).pack(side="left", padx=(4, 10))

        ttk.Checkbutton(
            row1,
            text="自动映射为 U1 公开无锁",
            variable=self.var_auto_u1,
            style="Card.TCheckbutton",
            command=self._update_model_preview,
        ).pack(side="left", padx=(0, 10))
        ttk.Checkbutton(row1, text="列出历史版本", variable=self.var_list_all, style="Card.TCheckbutton").pack(side="left", padx=(0, 10))

        self.lbl_model_preview = tk.Label(row1, text="", bg=COLOR_CARD, fg=COLOR_SUCCESS, font=("Microsoft YaHei UI", 9, "bold"), anchor="w")
        self.lbl_model_preview.pack(side="left", fill="x", expand=True)

        self.lbl_model_warning = tk.Label(card_fw, text="", bg=COLOR_WARN_BG, fg=COLOR_WARN_FG, font=("Microsoft YaHei UI", 8), anchor="w", padx=8, pady=3)

        row_ver = ttk.Frame(card_fw, style="Card.TFrame")
        row_ver.pack(fill="x", pady=(4, 2))
        ttk.Label(row_ver, text="目标版本：", style="Card.TLabel").pack(side="left")
        self.combo_version = ttk.Combobox(row_ver, textvariable=self.var_selected_version, state="readonly", font=("Consolas", 9))
        self.combo_version.pack(side="left", fill="x", expand=True, padx=(4, 8))
        self._register(ttk.Button(row_ver, text="查询官方版本", command=self._on_check_update)).pack(side="left")

        self.lbl_bl_tip = tk.Label(
            card_fw,
            text="6 道防变砖安全闸已开启：硬件同系强校验 + BL 防回滚 + 电量 ≥35% + 磁盘 ≥20GB + 强制 MD5 + 跨刷防呆",
            bg=COLOR_WARN_BG,
            fg=COLOR_WARN_FG,
            font=("Microsoft YaHei UI", 8, "bold"),
            anchor="w",
            padx=8,
            pady=4,
        )
        self.lbl_bl_tip.pack(fill="x", pady=(4, 0))

        # 卡片 3：四大场景化一键按钮 + 常用参数
        card_act = self._make_card(parent, "3. 四大一键操作（按场景自动选最安全方案）")

        big_btns = tk.Frame(card_act, bg=COLOR_CARD)
        big_btns.pack(fill="x", pady=(6, 6))

        self.btn_flash_u1 = tk.Button(
            big_btns,
            text="一键刷美版 U1 无锁版\n(美版 U→U1 跨刷 · 清空数据)",
            bg=COLOR_PRIMARY,
            fg="#FFFFFF",
            activebackground=COLOR_PRIMARY_HOVER,
            activeforeground="#FFFFFF",
            relief="flat",
            cursor="hand2",
            font=("Microsoft YaHei UI", 9, "bold"),
            padx=10,
            pady=7,
            command=self._on_one_click_u1,
        )
        self._register(self.btn_flash_u1).pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.btn_flash_cn = tk.Button(
            big_btns,
            text="一键刷国行 / 港版 / 台版\n(0 系 CHC·TGY·BRI · 清空数据)",
            bg=COLOR_CN,
            fg="#FFFFFF",
            activebackground=COLOR_CN_HOVER,
            activeforeground="#FFFFFF",
            relief="flat",
            cursor="hand2",
            font=("Microsoft YaHei UI", 9, "bold"),
            padx=10,
            pady=7,
            command=self._on_one_click_greater_china,
        )
        self._register(self.btn_flash_cn).pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.btn_ota_update = tk.Button(
            big_btns,
            text="一键无损系统更新\n(同系同区升级 · HOME_CSC 保留数据)",
            bg=COLOR_UPDATE,
            fg="#FFFFFF",
            activebackground=COLOR_UPDATE_HOVER,
            activeforeground="#FFFFFF",
            relief="flat",
            cursor="hand2",
            font=("Microsoft YaHei UI", 9, "bold"),
            padx=10,
            pady=7,
            command=self._on_one_click_update,
        )
        self._register(self.btn_ota_update).pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.btn_restore = tk.Button(
            big_btns,
            text="一键还原原厂 / 紧急救砖\n(按原机档案刷回原版 · 救卡开机)",
            bg=COLOR_RESTORE,
            fg="#FFFFFF",
            activebackground=COLOR_RESTORE_HOVER,
            activeforeground="#FFFFFF",
            relief="flat",
            cursor="hand2",
            font=("Microsoft YaHei UI", 9, "bold"),
            padx=10,
            pady=7,
            command=self._on_one_click_restore,
        )
        self._register(self.btn_restore).pack(side="left", fill="x", expand=True)

        # 高级与辅助操作行
        row_opts = ttk.Frame(card_act, style="Card.TFrame")
        row_opts.pack(fill="x", pady=(2, 3))
        ttk.Checkbutton(row_opts, text="强制 MD5 校验", variable=self.var_verify_md5, style="Card.TCheckbutton").pack(side="left", padx=(0, 10))
        ttk.Checkbutton(row_opts, text="刷完自动重启", variable=self.var_auto_reboot, style="Card.TCheckbutton").pack(side="left", padx=(0, 10))
        ttk.Checkbutton(row_opts, text="忽略缓存重下", variable=self.var_force_redownload, style="Card.TCheckbutton").pack(side="left", padx=(0, 12))

        ttk.Label(row_opts, text="USB 后端：", style="Card.TLabel").pack(side="left")
        ttk.Combobox(row_opts, textvariable=self.var_usb_backend, values=["vcom", "nusb"], state="readonly", width=6).pack(side="left", padx=(3, 8))
        ttk.Label(row_opts, text="线程：", style="Card.TLabel").pack(side="left")
        ttk.Combobox(row_opts, textvariable=self.var_threads, values=["4", "8", "12", "16"], state="readonly", width=4).pack(side="left", padx=(3, 10))
        ttk.Label(row_opts, text="手动模式：", style="Card.TLabel").pack(side="left")
        ttk.Radiobutton(row_opts, text="CSC", value="csc", variable=self.var_csc_mode, style="Card.TRadiobutton").pack(side="left", padx=(2, 4))
        ttk.Radiobutton(row_opts, text="HOME_CSC", value="home_csc", variable=self.var_csc_mode, style="Card.TRadiobutton").pack(side="left")

        row_dir = ttk.Frame(card_act, style="Card.TFrame")
        row_dir.pack(fill="x", pady=(2, 0))
        ttk.Label(row_dir, text="固件目录：", style="Card.TLabel").pack(side="left")
        ttk.Entry(row_dir, textvariable=self.var_save_root, font=("Consolas", 8)).pack(side="left", fill="x", expand=True, padx=(4, 4))
        ttk.Label(row_dir, textvariable=self.var_cache_size, style="CardMuted.TLabel").pack(side="left", padx=(2, 6))
        ttk.Button(row_dir, text="浏览", width=5, command=self._on_browse_dir).pack(side="left", padx=(0, 3))
        ttk.Button(row_dir, text="打开", width=5, command=self._on_open_dir).pack(side="left", padx=(0, 3))
        self._register(ttk.Button(row_dir, text="清理缓存", width=8, command=self._on_clear_cache)).pack(side="left", padx=(0, 8))
        self._register(ttk.Button(row_dir, text="仅下载并校验固件", command=self._on_download_only)).pack(side="left", padx=(0, 6))
        self._register(ttk.Button(row_dir, text="本地目录直接刷机", command=self._on_flash_local)).pack(side="left")

    def _build_adb_tab(self, parent: ttk.Frame) -> None:
        # 卡片 A：Shizuku 激活
        card_sz = self._make_card(parent, "1. Shizuku 免 Root 系统级权限激活（美版锁 BL 推荐，不熔断 Knox）")
        tk.Label(
            card_sz,
            text="激活后可配合 Scene、冰箱、雹(Hail)、黑阈、App Ops 实现软件冻结、精简预装、高级系统管理，无需解锁 BL。",
            bg=COLOR_CARD,
            fg=COLOR_MUTED,
            font=("Microsoft YaHei UI", 8),
            anchor="w",
        ).pack(fill="x", pady=(3, 5))

        sz_btns = ttk.Frame(card_sz, style="Card.TFrame")
        sz_btns.pack(fill="x", pady=(0, 4))
        self.btn_activate_shizuku = tk.Button(
            sz_btns,
            text="一键激活 Shizuku 服务",
            bg=COLOR_SUCCESS,
            fg="#FFFFFF",
            activebackground="#115E59",
            activeforeground="#FFFFFF",
            relief="flat",
            cursor="hand2",
            font=("Microsoft YaHei UI", 9, "bold"),
            padx=14,
            pady=5,
            command=self._on_activate_shizuku,
        )
        self._register(self.btn_activate_shizuku).pack(side="left", padx=(0, 8))
        self._register(ttk.Button(sz_btns, text="检测 Shizuku 状态", command=self._on_check_shizuku)).pack(side="left", padx=(0, 8))
        self._register(ttk.Button(sz_btns, text="开启无线 ADB (5555 端口)", command=self._on_enable_tcpip)).pack(side="left")

        self.lbl_shizuku = tk.Label(
            card_sz,
            textvariable=self.var_shizuku_status,
            bg=COLOR_WARN_BG,
            fg=COLOR_WARN_FG,
            font=("Microsoft YaHei UI", 9),
            anchor="w",
            padx=8,
            pady=4,
        )
        self.lbl_shizuku.pack(fill="x", pady=(3, 0))

        # 卡片 B：samloader 原生修改 CSC 销售码（挖煤模式）
        card_csc = self._make_card(parent, "2. 修改 CSC 销售代码（使用 samloader-rs 原生 --csc-code，挖煤模式）")
        row_csc = ttk.Frame(card_csc, style="Card.TFrame")
        row_csc.pack(fill="x", pady=(5, 2))
        ttk.Label(row_csc, text="目标 3 位 CSC：", style="Card.TLabel").pack(side="left")
        self._register(
            ttk.Combobox(row_csc, textvariable=self.var_change_csc_code, values=CSC_PRESETS, width=18, font=("Microsoft YaHei UI", 9))
        ).pack(side="left", padx=(4, 8))
        self._register(ttk.Button(row_csc, text="写入 CSC 销售码 (需进挖煤)", command=self._on_change_csc)).pack(side="left", padx=(0, 10))
        ttk.Label(
            row_csc,
            text="提示：改码需目标 CSC 包含在当前固件 OYM/OYN 区域包内（如 U1 下切 XAA/TMB/VZW/ATT）。",
            style="CardMuted.TLabel",
        ).pack(side="left")

        # 卡片 C：常用三星免 Root ADB 工具箱
        card_tools = self._make_card(parent, "3. 常用三星免 Root ADB 快捷工具")
        row_quick = ttk.Frame(card_tools, style="Card.TFrame")
        row_quick.pack(fill="x", pady=(5, 5))
        self._register(ttk.Button(row_quick, text="查看 CSC / 运营商详情", command=self._on_inspect_csc)).pack(side="left", padx=(0, 6))
        self._register(ttk.Button(row_quick, text="导出设备快照 (.txt)", command=self._on_export_device_snapshot)).pack(side="left", padx=(0, 6))
        self._register(ttk.Button(row_quick, text="安装本地 APK", command=self._on_install_apk)).pack(side="left", padx=(0, 6))
        self._register(ttk.Button(row_quick, text="动画提速 (0.5x)", command=lambda: self._on_set_anim_scale("0.5"))).pack(side="left", padx=(0, 6))
        self._register(ttk.Button(row_quick, text="恢复动画 (1.0x)", command=lambda: self._on_set_anim_scale("1.0"))).pack(side="left", padx=(0, 6))
        self._register(ttk.Button(row_quick, text="重启进 Recovery", command=lambda: self._on_adb_reboot("recovery"))).pack(side="left", padx=(0, 6))
        self._register(ttk.Button(row_quick, text="Modem 进挖煤", command=self._on_samloader_reboot_download)).pack(side="left")

        row_pkg = ttk.Frame(card_tools, style="Card.TFrame")
        row_pkg.pack(fill="x", pady=(2, 4))
        ttk.Label(row_pkg, text="应用包名：", style="Card.TLabel").pack(side="left")
        self._register(ttk.Entry(row_pkg, textvariable=self.var_pkg_name, width=32, font=("Consolas", 9))).pack(side="left", padx=(4, 6))
        self._register(ttk.Button(row_pkg, text="停用(冻结)", command=self._on_disable_pkg)).pack(side="left", padx=(0, 4))
        self._register(ttk.Button(row_pkg, text="恢复(启用)", command=self._on_enable_pkg)).pack(side="left", padx=(0, 6))
        self._register(ttk.Button(row_pkg, text="列出已停用包", command=lambda: self._on_list_pkgs("-d"))).pack(side="left", padx=(0, 4))
        self._register(ttk.Button(row_pkg, text="列出第三方包", command=lambda: self._on_list_pkgs("-3"))).pack(side="left")

        row_shell = ttk.Frame(card_tools, style="Card.TFrame")
        row_shell.pack(fill="x", pady=(2, 0))
        ttk.Label(row_shell, text="adb shell：", style="Card.TLabel").pack(side="left")
        self._register(ttk.Entry(row_shell, textvariable=self.var_custom_adb, font=("Consolas", 9))).pack(side="left", fill="x", expand=True, padx=(4, 6))
        self._register(ttk.Button(row_shell, text="执行命令", command=self._on_run_custom_shell)).pack(side="left")

    def _make_card(self, parent: tk.Widget, title: str, expand: bool = False) -> tk.Frame:
        outer = tk.Frame(parent, bg=COLOR_CARD, highlightbackground=COLOR_BORDER, highlightthickness=1)
        outer.pack(fill="both" if expand else "x", expand=expand, pady=(0, 6))
        inner = tk.Frame(outer, bg=COLOR_CARD, padx=10, pady=7)
        inner.pack(fill="both", expand=True)
        ttk.Label(inner, text=title, style="CardTitle.TLabel").pack(anchor="w")
        return inner

    def _bind_events(self) -> None:
        self.var_model_input.trace_add("write", lambda *_: self._update_model_preview())
        self.var_csc.trace_add("write", lambda *_: self._update_model_preview())
        self.combo_csc.bind("<<ComboboxSelected>>", self._on_csc_preset_selected)
        self.combo_version.bind("<<ComboboxSelected>>", lambda *_: self._refresh_bl_banner())

    def _on_csc_preset_selected(self, _event: object = None) -> None:
        csc = extract_csc_code(self.var_csc.get())
        # 选择国行/港版/台版/欧版/韩版等非北美区域时，自动关闭 U1 映射避免错配 SM-xxxxU1
        if csc and csc not in NORTH_AMERICA_CSCS and self.var_auto_u1.get():
            self.var_auto_u1.set(False)
            self._update_model_preview()

    def _refresh_backup_label(self) -> None:
        self.backup_profile = load_backup_profile()
        if self.backup_profile:
            self.var_backup_summary.set(f"✓ {self.backup_profile.display_summary()}")
            self.lbl_backup.configure(bg=COLOR_SUCCESS_BG, fg=COLOR_SUCCESS)
        else:
            self.var_backup_summary.set("原机档案：尚未存档（首次插线点击「ADB 读机并存档」后自动保存，便于日后一键还原原厂）")
            self.lbl_backup.configure(bg=COLOR_WARN_BG, fg=COLOR_WARN_FG)

    def _check_kernels_on_start(self) -> None:
        if self.samloader_exe:
            self._append_log(f"刷机内核已就绪：{self.samloader_exe}")
        else:
            self._append_log("【错误】未找到内置 samloader.exe。")
        if self.adb_exe:
            self._append_log(f"ADB 内核已就绪：{self.adb_exe}")
        else:
            self._append_log("【提示】未找到内置 adb.exe。")
        if self.backup_profile:
            self._append_log(f"已加载本地原机档案：{self.backup_profile.display_summary()}")

    def _update_model_preview(self) -> None:
        res = normalize_model(self.var_model_input.get(), force_u1=self.var_auto_u1.get())
        csc = extract_csc_code(self.var_csc.get()) or "XAA"
        if res.valid:
            self.lbl_model_preview.configure(text=f"→ {res.target_model} ({csc})", fg=COLOR_SUCCESS)
        else:
            self.lbl_model_preview.configure(text=res.message, fg=COLOR_DANGER)

        if res.warning:
            self.lbl_model_warning.configure(text=res.warning)
            if not self.lbl_model_warning.winfo_ismapped():
                self.lbl_model_warning.pack(fill="x", pady=(2, 0))
        elif self.lbl_model_warning.winfo_ismapped():
            self.lbl_model_warning.pack_forget()

    def _refresh_bl_banner(self) -> None:
        ver = self._get_selected_version_info()
        dev = self.connected_adb_info
        if ver and dev and dev.bl_decimal is not None:
            can_flash, msg = compare_bl_levels(dev.bl_bit, dev.bl_decimal, ver.bl_bit, ver.bl_decimal)
            if can_flash is True:
                self.lbl_bl_tip.configure(text=f"✓ {msg}", bg=COLOR_SUCCESS_BG, fg=COLOR_SUCCESS)
            elif can_flash is False:
                self.lbl_bl_tip.configure(text=f"✗ {msg}", bg=COLOR_DANGER_BG, fg=COLOR_DANGER)
            else:
                self.lbl_bl_tip.configure(text=msg, bg=COLOR_WARN_BG, fg=COLOR_WARN_FG)
        elif ver:
            self.lbl_bl_tip.configure(
                text=f"目标版本 PDA：{ver.pda} | 目标 BL 位：{ver.bl_display}（刷前将自动执行 6 道防变砖校验）",
                bg=COLOR_WARN_BG,
                fg=COLOR_WARN_FG,
            )
        elif dev and dev.bl_bit:
            self.lbl_bl_tip.configure(
                text=f"已读取手机当前 BL 位：{dev.bl_display} | 电量：{dev.battery_level if dev.battery_level is not None else '?'}%（点击「查询官方版本」或直接一键操作）",
                bg=COLOR_SUCCESS_BG,
                fg=COLOR_SUCCESS,
            )

    def _get_validated_target(self, force_u1_override: Optional[bool] = None) -> Optional[tuple[str, str]]:
        force_u1 = self.var_auto_u1.get() if force_u1_override is None else force_u1_override
        res = normalize_model(self.var_model_input.get(), force_u1=force_u1)
        if not res.valid:
            messagebox.showwarning("型号无效", res.message)
            return None
        csc = extract_csc_code(self.var_csc.get())
        if len(csc) != 3 or not csc.isalnum():
            messagebox.showwarning("区域代码无效", "请选择或输入 3 位三星 CSC 区域代码，例如美版公开无锁为 XAA。")
            return None
        if res.warning:
            ok = messagebox.askyesno("跨区域型号确认", f"{res.warning}\n\n确定仍要以 {res.target_model} ({csc}) 继续吗？")
            if not ok:
                return None
        return res.target_model, csc

    def _get_selected_version_info(self) -> Optional[FirmwareVersionInfo]:
        idx = self.combo_version.current()
        if 0 <= idx < len(self.versions):
            return self.versions[idx]
        return None

    def _on_browse_dir(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.var_save_root.get() or str(app_base_dir()))
        if chosen:
            self.var_save_root.set(chosen)
            self._refresh_cache_size_async()

    def _on_open_dir(self) -> None:
        path = Path(self.var_save_root.get().strip() or str(app_base_dir() / "firmware"))
        path.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(path))

    def _on_open_logs_dir(self) -> None:
        path = logs_dir()
        if os.name == "nt":
            os.startfile(str(path))

    def _on_open_driver_page(self) -> None:
        webbrowser.open(SAMSUNG_USB_DRIVER_URL)
        self._append_log(f"已打开三星官方 USB 驱动下载页：{SAMSUNG_USB_DRIVER_URL}")

    def _refresh_cache_size_async(self) -> None:
        target = Path(self.var_save_root.get().strip() or str(app_base_dir() / "firmware"))

        def calc() -> None:
            size = calculate_dir_size_bytes(target)
            label = f"缓存：{format_bytes(size)}"
            self._post_ui(lambda s=label: self.var_cache_size.set(s))

        threading.Thread(target=calc, daemon=True).start()

    def _on_clear_cache(self) -> None:
        target = Path(self.var_save_root.get().strip() or str(app_base_dir() / "firmware"))
        size = calculate_dir_size_bytes(target)
        if size <= 0 and (not target.exists() or not any(target.iterdir())):
            messagebox.showinfo("缓存为空", f"当前固件目录暂无可清理文件：\n{target}")
            return
        if not messagebox.askyesno(
            "确认清理固件缓存",
            f"将删除以下目录内所有已下载的固件缓存（约 {format_bytes(size)}）：\n{target}\n\n"
            "注意：不会影响 backups 目录中的原机档案和 PIT 备份。\n确定清理吗？",
            icon="warning",
        ):
            return
        try:
            removed, freed = clear_firmware_cache(target)
            self._append_log(f"已清理固件缓存：删除 {removed} 项，释放 {format_bytes(freed)}")
            self.var_status.set(f"固件缓存已清理，释放 {format_bytes(freed)}")
            self._refresh_cache_size_async()
        except Exception as exc:
            messagebox.showerror("清理失败", str(exc))

    def _clear_log(self) -> None:
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.configure(state="disabled")
        self._last_line_was_cr = False

    def _copy_log(self) -> None:
        content = self.txt_log.get("1.0", "end-1c")
        self.root.clipboard_clear()
        self.root.clipboard_append(content)
        self.var_status.set("日志已复制到剪贴板")

    def _append_log(self, text: str, replace_last: bool = False) -> None:
        self.txt_log.configure(state="normal")
        if replace_last and self._last_line_was_cr:
            self.txt_log.delete("end-2l", "end-1l")
        self.txt_log.insert("end", text + "\n")
        self.txt_log.see("end")
        self.txt_log.configure(state="disabled")
        self._last_line_was_cr = replace_last
        if not replace_last:
            self.file_logger.write_line(text)

    def _post_ui(self, fn: Callable[[], None]) -> None:
        self.ui_queue.put(fn)

    def _drain_ui_queue(self) -> None:
        while True:
            try:
                fn = self.ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception as exc:
                self._append_log(f"[UI 异常] {exc}")
        self.root.after(50, self._drain_ui_queue)

    def _set_busy(self, busy: bool, indeterminate: bool = True) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        for widget in self.interactive_widgets:
            widget.configure(state=state)
        self.combo_version.configure(state="disabled" if busy else "readonly")
        self.btn_stop.configure(state="normal" if busy else "disabled")
        if busy:
            if indeterminate:
                self.progress.configure(mode="indeterminate")
                self.progress.start(12)
            else:
                self.progress.stop()
                self.progress.configure(mode="determinate", value=0)
        else:
            self.progress.stop()
            self.progress.configure(mode="determinate")
            self.flashing_now = False

    def _set_progress(self, pct: Optional[float]) -> None:
        if pct is None:
            return
        if str(self.progress.cget("mode")) != "determinate":
            self.progress.stop()
            self.progress.configure(mode="determinate")
        self.progress.configure(value=pct)

    def _set_device_badge(self, text: str, ok: bool) -> None:
        self.var_device_badge.set(f"设备状态：{text}")
        self.lbl_device_badge.configure(bg="#065F46" if ok else "#7F1D1D", fg="#FFFFFF")

    def _start_worker(self, target: Callable[[], None]) -> None:
        if self.busy:
            return
        if self.runner:
            self.runner.reset_cancel()
        if self.adb:
            self.adb.reset_cancel()
        self._set_busy(True, indeterminate=True)
        threading.Thread(target=target, daemon=True).start()

    def _run_samloader(self, args: List[str], track_progress: bool = False) -> tuple[int, str]:
        assert self.runner is not None
        self._post_ui(lambda: self._append_log(f"> samloader {' '.join(args)}"))
        return self.runner.run(
            args,
            on_line=lambda line, is_cr: self._post_ui(lambda l=line, cr=is_cr: self._append_log(l, replace_last=cr)),
            on_progress=(lambda pct: self._post_ui(lambda p=pct: self._set_progress(p))) if track_progress else None,
        )

    def _run_adb(self, args: List[str], timeout: Optional[float] = 30) -> tuple[int, str]:
        assert self.adb is not None
        self._post_ui(lambda: self._append_log(f"> adb {' '.join(args)}"))
        return self.adb.run(
            args,
            on_line=lambda line, is_cr: self._post_ui(lambda l=line, cr=is_cr: self._append_log(l, replace_last=cr)),
            timeout=timeout,
        )

    def _ask_yes_no_from_worker(self, title: str, message: str, icon: str = "warning") -> bool:
        evt = threading.Event()
        box = {"ok": False}

        def ask() -> None:
            box["ok"] = messagebox.askyesno(title, message, icon=icon)
            evt.set()

        self._post_ui(ask)
        evt.wait()
        return box["ok"]

    def _on_stop_task(self) -> None:
        if self.flashing_now:
            ok = messagebox.askyesno(
                "高危防变砖警告",
                "当前正在向手机写入系统分区！强行中断极易导致无法开机（需重新进挖煤救砖恢复）。\n\n确定强行终止吗？",
                icon="error",
            )
            if not ok:
                return
        stopped = False
        if self.runner:
            stopped = self.runner.cancel() or stopped
        if self.adb:
            stopped = self.adb.cancel() or stopped
        if stopped:
            self._append_log("已请求终止当前任务...")
            self.var_status.set("正在停止任务...")

    # ========================= 连接检测、存档与 PIT 备份 =========================

    def _apply_adb_device_info(self, info: AdbDeviceInfo, force_save_profile: bool = False) -> None:
        profile, created = save_backup_profile(info, force_overwrite=force_save_profile)

        def update() -> None:
            self.connected_adb_info = info
            self.backup_profile = profile
            self.var_adb_summary.set(f"开机 ADB：{info.summary_line()}")
            if info.model:
                parts = split_samsung_model(info.model)
                if parts and parts[1] and parts[1] not in NORTH_AMERICA_FAMILY:
                    self.var_auto_u1.set(False)
                self.var_model_input.set(info.model)
                if parts and parts[1] and parts[1] not in NORTH_AMERICA_FAMILY and info.active_csc:
                    for preset in CSC_PRESETS:
                        if extract_csc_code(preset) == info.active_csc.upper():
                            self.var_csc.set(preset)
                            break
            self._set_device_badge(f"ADB：{info.model or info.serial} (BL:{info.bl_bit or '?'})", True)
            self._refresh_backup_label()
            self._refresh_bl_banner()
            if created:
                self._append_log(f"[原机档案] 已自动存档：{profile.display_summary()}")

        self._post_ui(update)

    def _on_full_connection_check(self) -> None:
        backend = self.var_usb_backend.get()

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set("正在全面检测 Windows 驱动、开机 ADB 与挖煤连接..."))
                self._post_ui(lambda: self._append_log("=== 开始全面连接检测 ==="))

                drv = inspect_windows_samsung_drivers()
                self._post_ui(lambda s=drv.summary_text(): self.var_driver_summary.set(f"驱动 / 端口：{s}"))
                self._post_ui(lambda s=drv.summary_text(): self._append_log(f"[驱动检测] {s}"))
                for item in drv.modem_ports + drv.adb_interfaces + drv.problem_devices:
                    self._post_ui(lambda i=item: self._append_log(f"  - {i}"))

                badge_text = "未检测到设备"
                badge_ok = False

                if self.adb:
                    info, msg = self.adb.read_device_info()
                    if info and info.state == "device":
                        self._apply_adb_device_info(info)
                        badge_text = f"ADB：{info.model or info.serial} (BL:{info.bl_bit or '?'})"
                        badge_ok = True
                        self._post_ui(lambda m=msg: self._append_log(f"[ADB 读机] {m}"))
                    else:
                        self._post_ui(lambda m=msg: self.var_adb_summary.set(f"开机 ADB：{m}"))
                        self._post_ui(lambda m=msg: self._append_log(f"[ADB 读机] {m}"))
                        if info and info.state == "unauthorized":
                            badge_text = "ADB 待手机点击允许"

                if self.runner:
                    code, out = self._run_samloader(["--usb-backend", backend, "detect", "--json"])
                    if code == 0:
                        parsed = parse_detect_json(out)
                        dl_model, dl_serial = extract_detect_device_info(parsed)
                        detail = " / ".join(x for x in (dl_model, dl_serial) if x)
                        badge_text = f"挖煤已连：{detail}" if detail else "挖煤模式已连接"
                        badge_ok = True
                        self._post_ui(lambda t=badge_text: self._append_log(f"[挖煤检测] {t}"))

                self._post_ui(lambda t=badge_text, ok=badge_ok: self._set_device_badge(t, ok))
                self._post_ui(lambda t=badge_text: self.var_status.set(f"全面检测完成：{t}"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_adb_read_device(self) -> None:
        if not self.adb:
            messagebox.showerror("缺少 ADB", "未找到内置 adb.exe。")
            return

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set("正在读取开机手机型号、CSC、BL 位与电量..."))
                info, msg = self.adb.read_device_info()
                self._post_ui(lambda m=msg: self._append_log(f"[ADB 读机] {m}"))
                if info and info.state == "device":
                    self._apply_adb_device_info(info, force_save_profile=False)
                    self._post_ui(lambda i=info: self.var_status.set(f"已读取 {i.model}（BL位 {i.bl_display}，电量 {i.battery_level}%）"))
                else:
                    self._post_ui(lambda m=msg: self.var_adb_summary.set(f"开机 ADB：{m}"))
                    self._post_ui(lambda m=msg: self.var_status.set(m))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_force_save_profile(self) -> None:
        if not self.adb:
            return
        if not messagebox.askyesno(
            "更新原机档案",
            "将把当前通过 ADB 连接的手机覆盖保存为新的「原机档案」（用于一键还原原厂）。\n"
            "注意：如果你已经刷成 U1 了，不要覆盖原来的 U 版档案，除非换了新手机。\n\n确定更新吗？",
        ):
            return

        def worker() -> None:
            try:
                info, msg = self.adb.read_device_info()
                if info and info.state == "device":
                    self._apply_adb_device_info(info, force_save_profile=True)
                    self._post_ui(lambda: self.var_status.set("原机档案已更新保存"))
                else:
                    self._post_ui(lambda m=msg: messagebox.showwarning("无法更新档案", m))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_detect_download_mode(self) -> None:
        if not self.runner:
            return
        backend = self.var_usb_backend.get()

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set(f"正在检测挖煤模式设备（USB 后端: {backend}）..."))
                code, out = self._run_samloader(["--usb-backend", backend, "detect", "--json"])
                if code == 0:
                    info = parse_detect_json(out)
                    dl_model, dl_serial = extract_detect_device_info(info)
                    detail = " / ".join(x for x in (dl_model, dl_serial) if x)
                    summary = f"挖煤已连：{detail}" if detail else "已连接挖煤设备"
                    self._post_ui(lambda s=summary: self._set_device_badge(s, True))
                    self._post_ui(lambda s=summary: self.var_status.set(f"设备检测成功：{s}"))
                else:
                    self._post_ui(lambda: self._set_device_badge("未检测到挖煤设备", False))
                    self._post_ui(lambda: self.var_status.set("未检测到挖煤设备：请先让手机进 Download Mode 并确认三星驱动正常"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_dump_pit(self) -> None:
        if not self.runner:
            return
        if not messagebox.askyesno(
            "备份本机 PIT 分区表",
            "将从处于挖煤模式（Download Mode）的手机导出官方 PIT 分区表备份到本地 backups 目录（只读操作，不修改手机）。\n\n是否开始等待挖煤设备并备份？",
        ):
            return
        backend = self.var_usb_backend.get()
        tag = (self.connected_adb_info.model if self.connected_adb_info else self.var_model_input.get().strip()) or "samsung"
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        pit_path = backup_dir() / f"pit_{tag}_{ts}.pit"

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set("正在等待挖煤模式手机连接并导出 PIT 分区表备份..."))
                code, _ = self._run_samloader(["--usb-backend", backend, "dump-pit", "--wait", "--no-reboot", "--output", str(pit_path)])
                if self._check_cancelled():
                    return
                if code == 0 and pit_path.is_file():
                    update_profile_pit_path(pit_path)
                    self._post_ui(self._refresh_backup_label)
                    self._post_ui(lambda p=pit_path: self._append_log(f"PIT 分区表备份成功：{p}"))
                    self._post_ui(lambda p=pit_path: self.var_status.set(f"PIT 备份成功：{p.name}"))
                else:
                    self._post_ui(lambda: self.var_status.set("PIT 备份失败，请确认手机处于挖煤模式并检查日志"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_samloader_reboot_download(self) -> None:
        if not self.runner:
            return
        if not messagebox.askyesno("Modem 指令进挖煤", "将通过三星 Modem 通道发送进入 Download Mode 指令，确定继续？"):
            return
        backend = self.var_usb_backend.get()

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set("正在发送 Modem 进入挖煤指令..."))
                code, _ = self._run_samloader(["--usb-backend", backend, "reboot-download"])
                self._post_ui(lambda: self.var_status.set("指令已发送" if code == 0 else "发送失败，请优先用「ADB 进挖煤」或手动按键"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    # ========================= 三大场景化一键刷机 / 更新 / 还原 =========================

    def _on_check_update(self) -> None:
        if not self.runner:
            return
        target = self._get_validated_target()
        if not target:
            return
        model, csc = target
        list_all = self.var_list_all.get()

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set(f"正在查询 {model} ({csc}) 官方固件版本..."))
                args = ["check-update", "-m", model, "-r", csc]
                if list_all:
                    args.append("-a")
                code, out = self._run_samloader(args)
                if self._check_cancelled():
                    return
                if code != 0:
                    self._post_ui(lambda: self.var_status.set("查询失败，请检查型号、CSC 或网络连接"))
                    return
                parsed = parse_firmware_versions(out)
                if not parsed:
                    self._post_ui(lambda: self.var_status.set("未解析到可用固件版本"))
                    return

                def apply_versions() -> None:
                    self.versions = parsed
                    self.combo_version["values"] = [v.display_label for v in parsed]
                    self.combo_version.current(0)
                    self._refresh_bl_banner()
                    latest = parsed[0]
                    self.var_status.set(f"查询成功：共 {len(parsed)} 个版本，最新 PDA={latest.pda}（BL位: {latest.bl_display}）")

                self._post_ui(apply_versions)
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_one_click_u1(self) -> None:
        """场景 1：一键刷成美版公开无锁 U1（强制 CSC 清空数据，最稳妥）。"""
        if extract_csc_code(self.var_csc.get()) not in NORTH_AMERICA_CSCS:
            self.var_csc.set(CSC_PRESETS[0])
        target = self._get_validated_target(force_u1_override=True)
        if not target:
            return
        model, csc = target
        self._start_pipeline(
            mode_title="一键刷成 U1 无锁版（清空数据）",
            model=model,
            csc=csc,
            use_home_csc=False,
            flash_after=True,
            is_update_mode=False,
            selected_ver=self._get_selected_version_info(),
        )

    def _on_one_click_greater_china(self) -> None:
        """场景 2：一键刷入国行 (CHC) / 港版 (TGY) / 台版 (BRI) 0 系官方固件（CSC 清空数据）。"""
        picked = self._prompt_greater_china_target()
        if not picked:
            return
        model, csc, preset_label, region_label = picked

        self.var_auto_u1.set(False)
        self.var_model_input.set(model)
        self.var_csc.set(preset_label)
        self._update_model_preview()

        self._start_pipeline(
            mode_title=f"一键刷入{region_label}（清空数据）",
            model=model,
            csc=csc,
            use_home_csc=False,
            flash_after=True,
            is_update_mode=False,
            selected_ver=None,
        )

    def _prompt_greater_china_target(self) -> Optional[tuple[str, str, str, str]]:
        """弹出国行 / 港版 / 台版目标选择窗口，自动校验 0 系机型并在跨硬件时高亮提醒。"""
        dlg = tk.Toplevel(self.root)
        dlg.title("选择目标区域：国行 / 港版 / 台版（0 系官方包）")
        dlg.configure(bg=COLOR_BG)
        dlg.resizable(False, False)
        dlg.transient(self.root)
        dlg.grab_set()

        result_box: dict = {"value": None}

        # 默认预填：若已连 ADB 且为 0 系机则直接填真机型号；否则沿用输入框内容
        initial_raw = (
            self.connected_adb_info.model
            if (self.connected_adb_info and self.connected_adb_info.model)
            else self.var_model_input.get().strip()
        ) or "SM-F9360"
        cur_csc = extract_csc_code(self.var_csc.get())
        default_csc = cur_csc if cur_csc in ("CHC", "TGY", "BRI") else "CHC"

        var_raw_model = tk.StringVar(value=initial_raw)
        var_region_csc = tk.StringVar(value=default_csc)

        wrap = tk.Frame(dlg, bg=COLOR_CARD, padx=16, pady=14, highlightbackground=COLOR_BORDER, highlightthickness=1)
        wrap.pack(fill="both", expand=True, padx=12, pady=12)

        tk.Label(
            wrap,
            text="一键刷入国行 / 港版 / 台版官方固件（适用 0 系高通机型）",
            bg=COLOR_CARD,
            fg=COLOR_CN,
            font=("Microsoft YaHei UI", 10, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        row_m = tk.Frame(wrap, bg=COLOR_CARD)
        row_m.pack(fill="x", pady=(0, 6))
        tk.Label(row_m, text="目标机型：", bg=COLOR_CARD, fg=COLOR_TEXT, font=("Microsoft YaHei UI", 9)).pack(side="left")
        entry_m = ttk.Entry(row_m, textvariable=var_raw_model, width=18, font=("Consolas", 10, "bold"))
        entry_m.pack(side="left", padx=(4, 10))
        lbl_preview = tk.Label(row_m, text="", bg=COLOR_CARD, fg=COLOR_SUCCESS, font=("Microsoft YaHei UI", 9, "bold"), anchor="w")
        lbl_preview.pack(side="left", fill="x", expand=True)

        lbl_warn = tk.Label(
            wrap,
            text="",
            bg=COLOR_DANGER_BG,
            fg=COLOR_DANGER,
            font=("Microsoft YaHei UI", 8, "bold"),
            anchor="w",
            justify="left",
            wraplength=520,
            padx=8,
            pady=5,
        )

        tk.Label(
            wrap,
            text="选择要刷入的目标地区版本（跨区互刷将自动采用 CSC 清空数据模式以防卡开机）：",
            bg=COLOR_CARD,
            fg=COLOR_MUTED,
            font=("Microsoft YaHei UI", 8),
            anchor="w",
        ).pack(fill="x", pady=(6, 4))

        for code, title, _preset, desc in GREATER_CHINA_OPTIONS:
            opt_frame = tk.Frame(wrap, bg=COLOR_BG, padx=10, pady=6)
            opt_frame.pack(fill="x", pady=3)
            tk.Radiobutton(
                opt_frame,
                text=title,
                value=code,
                variable=var_region_csc,
                bg=COLOR_BG,
                fg=COLOR_TEXT,
                activebackground=COLOR_BG,
                font=("Microsoft YaHei UI", 9, "bold"),
                anchor="w",
            ).pack(fill="x")
            tk.Label(
                opt_frame,
                text=f"    {desc}",
                bg=COLOR_BG,
                fg=COLOR_MUTED,
                font=("Microsoft YaHei UI", 8),
                anchor="w",
            ).pack(fill="x")

        def refresh_preview(*_: object) -> None:
            res = normalize_greater_china_model(var_raw_model.get())
            csc_code = var_region_csc.get()
            if res.valid:
                lbl_preview.configure(text=f"→ {res.target_model} ({csc_code})", fg=COLOR_SUCCESS)
            else:
                lbl_preview.configure(text=res.message, fg=COLOR_DANGER)

            warn_parts: List[str] = []
            if res.warning:
                warn_parts.append(res.warning)
            if self.connected_adb_info and self.connected_adb_info.state == "device" and self.connected_adb_info.model and res.valid:
                compat, _, compat_msg = validate_hardware_compatibility(self.connected_adb_info.model, res.target_model)
                if not compat:
                    warn_parts.append(f"当前已连真机拦截提醒：{compat_msg}")

            if warn_parts:
                lbl_warn.configure(text="\n".join(warn_parts))
                if not lbl_warn.winfo_ismapped():
                    lbl_warn.pack(fill="x", pady=(2, 4), after=row_m)
            elif lbl_warn.winfo_ismapped():
                lbl_warn.pack_forget()

        var_raw_model.trace_add("write", refresh_preview)
        var_region_csc.trace_add("write", refresh_preview)
        refresh_preview()

        btns = tk.Frame(wrap, bg=COLOR_CARD)
        btns.pack(fill="x", pady=(10, 0))

        def on_confirm() -> None:
            res = normalize_greater_china_model(var_raw_model.get())
            if not res.valid:
                messagebox.showwarning("型号无效", res.message, parent=dlg)
                return
            csc_code = var_region_csc.get()
            matched = next((item for item in GREATER_CHINA_OPTIONS if item[0] == csc_code), GREATER_CHINA_OPTIONS[0])
            if res.warning:
                ok = messagebox.askyesno(
                    "跨硬件区域确认",
                    f"{res.warning}\n\n（注意：若当前连接的是非 0 版真机，后续 6 道防变砖安全闸仍会强制拦截。）\n确定仍以 {res.target_model} ({csc_code}) 继续吗？",
                    icon="warning",
                    parent=dlg,
                )
                if not ok:
                    return
            result_box["value"] = (res.target_model, matched[0], matched[2], matched[1])
            dlg.destroy()

        tk.Button(
            btns,
            text="确认并开始下载/刷机",
            bg=COLOR_CN,
            fg="#FFFFFF",
            activebackground=COLOR_CN_HOVER,
            activeforeground="#FFFFFF",
            relief="flat",
            cursor="hand2",
            font=("Microsoft YaHei UI", 9, "bold"),
            padx=14,
            pady=6,
            command=on_confirm,
        ).pack(side="right")
        ttk.Button(btns, text="取消", command=dlg.destroy).pack(side="right", padx=(0, 8))

        dlg.update_idletasks()
        dw, dh = dlg.winfo_reqwidth(), dlg.winfo_reqheight()
        rx = self.root.winfo_rootx() + max(20, (self.root.winfo_width() - dw) // 2)
        ry = self.root.winfo_rooty() + max(20, (self.root.winfo_height() - dh) // 2)
        dlg.geometry(f"+{rx}+{ry}")
        entry_m.focus_set()
        self.root.wait_window(dlg)
        return result_box["value"]

    def _on_one_click_update(self) -> None:
        """场景 2：一键无损系统更新（使用 HOME_CSC 保留应用与数据）。"""
        if self.connected_adb_info and self.connected_adb_info.model:
            model = self.connected_adb_info.model
            csc = extract_csc_code(self.var_csc.get()) or self.connected_adb_info.active_csc or "XAA"
        else:
            target = self._get_validated_target()
            if not target:
                return
            model, csc = target

        self._start_pipeline(
            mode_title="一键无损系统更新（保留数据 HOME_CSC）",
            model=model,
            csc=csc,
            use_home_csc=True,
            flash_after=True,
            is_update_mode=True,
            selected_ver=None,  # 系统更新总是查最新稳定版
        )

    def _on_one_click_restore(self) -> None:
        """场景 3：一键还原原厂 / 紧急救砖（按原机档案或手动确认型号 + CSC 干净重刷）。"""
        profile = load_backup_profile()
        if profile:
            choice = messagebox.askyesnocancel(
                "一键还原原厂 / 紧急救砖",
                f"已检测到本机「原机档案」：\n"
                f"  • 原机型号：{profile.model}\n"
                f"  • 原机 CSC：{profile.restore_csc}"
                + (f"（原厂 {profile.original_csc}）" if profile.original_csc and profile.original_csc != profile.restore_csc else "")
                + f"\n  • 原机版本：{profile.pda or '未知'}（BL位：{profile.bl_bit or '?'}）\n\n"
                f"【是】按此原机档案下载最新官方原版四件套（CSC 清空并完整恢复原厂）；\n"
                f"【否】手动指定其他还原/救砖型号与 CSC；\n"
                f"【取消】返回。",
            )
            if choice is None:
                return
            if choice is True:
                restore_model, restore_csc = profile.model, profile.restore_csc
            else:
                manual = self._prompt_restore_target(profile.model, profile.restore_csc)
                if not manual:
                    return
                restore_model, restore_csc = manual
        else:
            default_model = self.var_model_input.get().strip().upper() or "SM-F936U"
            if not default_model.startswith("SM-"):
                default_model = f"SM-{default_model}"
            manual = self._prompt_restore_target(default_model, "TMB")
            if not manual:
                return
            restore_model, restore_csc = manual

        self._start_pipeline(
            mode_title="一键还原原厂 / 紧急救砖（CSC 完整恢复）",
            model=restore_model,
            csc=restore_csc,
            use_home_csc=False,
            flash_after=True,
            is_update_mode=False,
            selected_ver=None,
        )

    def _prompt_restore_target(self, default_model: str, default_csc: str) -> Optional[tuple[str, str]]:
        m = simpledialog.askstring(
            "指定还原/救砖型号",
            "请输入要还原/救砖的完整官方型号（如原版运营商 SM-F936U 或无锁 SM-F936U1）：",
            initialvalue=default_model,
            parent=self.root,
        )
        if not m:
            return None
        m = m.strip().upper()
        if not m.startswith("SM-"):
            m = f"SM-{m}"
        c = simpledialog.askstring(
            "指定还原/救砖区域 CSC",
            "请输入对应的 3 位 CSC 代码（如原版运营商 TMB / VZW / ATT，无锁 U1 为 XAA）：",
            initialvalue=default_csc,
            parent=self.root,
        )
        if not c:
            return None
        c = c.strip().upper()
        if len(c) != 3 or not c.isalnum():
            messagebox.showwarning("CSC 无效", "请输入 3 位字母/数字组合的 CSC 代码。")
            return None
        return m, c

    def _on_download_only(self) -> None:
        target = self._get_validated_target()
        if not target:
            return
        model, csc = target
        self._start_pipeline(
            mode_title="仅下载并校验固件",
            model=model,
            csc=csc,
            use_home_csc=(self.var_csc_mode.get() == "home_csc"),
            flash_after=False,
            is_update_mode=False,
            selected_ver=self._get_selected_version_info(),
        )

    def _start_pipeline(
        self,
        mode_title: str,
        model: str,
        csc: str,
        use_home_csc: bool,
        flash_after: bool,
        is_update_mode: bool,
        selected_ver: Optional[FirmwareVersionInfo],
    ) -> None:
        if not self.runner:
            return
        verify_md5 = self.var_verify_md5.get()
        auto_reboot = self.var_auto_reboot.get()
        force_redownload = self.var_force_redownload.get()
        backend = self.var_usb_backend.get()
        threads = self.var_threads.get().strip() or "8"
        save_root = Path(self.var_save_root.get().strip() or str(app_base_dir() / "firmware"))

        def worker() -> None:
            try:
                self._post_ui(lambda: self._append_log(f"================ {mode_title} ({model} / {csc}) ================"))

                # 若开机 ADB 在线，先刷新一次最新设备状态（电量、型号、BL 位、自动存档原机档案）
                adb_info = self.connected_adb_info
                if self.adb:
                    live_info, _ = self.adb.read_device_info()
                    if live_info and live_info.state == "device":
                        adb_info = live_info
                        self._apply_adb_device_info(live_info, force_save_profile=False)

                # 步骤 1：获取目标固件版本
                ver_info = selected_ver
                if ver_info is None or not ver_info.pda.startswith(model.replace("SM-", "")):
                    self._post_ui(lambda: self.var_status.set(f"步骤 1/4：查询 {model} ({csc}) 官方最新版本..."))
                    code, out = self._run_samloader(["check-update", "-m", model, "-r", csc])
                    if self._check_cancelled():
                        return
                    if code != 0:
                        self._post_ui(lambda: self.var_status.set(f"查询 {model} ({csc}) 固件失败，请检查型号与 CSC 组合"))
                        return
                    parsed = parse_firmware_versions(out)
                    if not parsed:
                        self._post_ui(lambda: self.var_status.set("未查询到可用官方固件版本"))
                        return
                    ver_info = parsed[0]

                    def sync_ver(items: List[FirmwareVersionInfo]) -> None:
                        self.versions = items
                        self.combo_version["values"] = [v.display_label for v in items]
                        self.combo_version.current(0)
                        self._refresh_bl_banner()

                    self._post_ui(lambda p=parsed: sync_ver(p))

                assert ver_info is not None

                # 无损更新场景：检查是否已经是最新版本
                if is_update_mode and adb_info and adb_info.pda:
                    if adb_info.pda.strip().upper().endswith(ver_info.pda.strip().upper()):
                        msg = f"你的手机当前已是最新官方版本（{ver_info.pda}），无需重复更新！"
                        self._post_ui(lambda m=msg: self._append_log(f"[系统更新] {m}"))
                        self._post_ui(lambda m=msg: self.var_status.set(m))
                        self._post_ui(lambda m=msg: messagebox.showinfo("已是最新版本", m))
                        return

                out_dir = save_root / f"{model}_{csc}_{ver_info.pda}"
                fw_files = find_firmware_files(out_dir, use_home_csc)
                need_download = force_redownload or not fw_files.is_complete()

                # 6 道防变砖安全闸集中校验
                safety = evaluate_flash_safety(
                    target_model=model,
                    target_version=ver_info,
                    use_home_csc=use_home_csc,
                    verify_md5=verify_md5,
                    save_dir=save_root,
                    need_download=need_download,
                    adb_info=adb_info,
                    is_update_mode=is_update_mode,
                    target_csc=csc,
                )
                for n in safety.notes:
                    self._post_ui(lambda t=n: self._append_log(f"[安全闸通过] {t}"))
                for w in safety.warnings:
                    self._post_ui(lambda t=w: self._append_log(f"[安全闸提醒] {t}"))

                if not safety.passed:
                    blocker_text = "\n\n".join(f"• {b}" for b in safety.blockers)
                    self._post_ui(lambda t=blocker_text: self._append_log(f"[安全闸硬拦截]\n{t}"))
                    self._post_ui(lambda: self.var_status.set("已触发防变砖安全拦截，请查看弹窗与日志说明"))
                    self._post_ui(lambda t=blocker_text: messagebox.showerror("防变砖安全闸拦截", f"为保护手机安全，已阻止本次操作：\n\n{t}"))
                    return

                # 步骤 2：下载并提取四件套
                out_dir.mkdir(parents=True, exist_ok=True)
                if need_download:
                    select_keys = "bl,ap,cp,home_csc" if use_home_csc else "bl,ap,cp,csc"
                    self._post_ui(
                        lambda: self.var_status.set(f"步骤 2/4：正在流式下载并解密 {model} ({ver_info.pda}) [{select_keys}]...")
                    )
                    dl_args = [
                        "download",
                        "-m",
                        model,
                        "-r",
                        csc,
                        "-j",
                        threads,
                        "-s",
                        select_keys,
                        "-d",
                        str(out_dir),
                    ]
                    if not ver_info.is_latest:
                        dl_args.extend(["-v", ver_info.download_version_arg])
                    if force_redownload:
                        dl_args.append("-f")

                    dl_stop = threading.Event()
                    dl_monitor = self._start_download_monitor(
                        out_dir=out_dir,
                        stop_event=dl_stop,
                        model=model,
                        pda=ver_info.pda,
                        total_parts=len(select_keys.split(",")),
                    )
                    try:
                        code, _ = self._run_samloader(dl_args, track_progress=True)
                    finally:
                        dl_stop.set()
                        dl_monitor.join(timeout=2.0)
                    if self._check_cancelled():
                        return
                    if code != 0:
                        self._post_ui(lambda: self.var_status.set("固件下载或解压失败，请查看日志（支持断点续传）"))
                        return
                    self._post_ui(self._refresh_cache_size_async)
                    fw_files = find_firmware_files(out_dir, use_home_csc)
                else:
                    self._post_ui(lambda: self._append_log(f"检测到本地已有完整四件套，直接复用：{out_dir}"))

                missing = fw_files.missing_names(use_home_csc)
                if missing:
                    self._post_ui(lambda m=missing: self.var_status.set(f"固件不完整，缺少：{', '.join(m)}"))
                    return

                # 步骤 3：MD5 校验
                if verify_md5:
                    code = self._run_verify_md5_with_progress(fw_files, step_prefix="步骤 3/4")
                    if self._check_cancelled():
                        return
                    if code != 0:
                        self._post_ui(lambda: self.var_status.set("MD5 校验失败！已中止刷机防止损坏机器，请勾选「忽略缓存重下」重试"))
                        self._post_ui(lambda: messagebox.showerror("MD5 校验失败", "固件包校验不通过，已强制中止刷机！"))
                        return

                if not flash_after:
                    self._post_ui(lambda: self._set_progress(100))
                    self._post_ui(lambda d=out_dir: self.var_status.set(f"完成！固件已下载并校验就绪：{d}"))
                    return

                # 如果开机 ADB 仍在线，询问是否自动帮你用 ADB 重启进挖煤模式
                if self.adb and adb_info and adb_info.state == "device":
                    confirmed = self._confirm_flash_from_worker(
                        mode_title=mode_title,
                        model=model,
                        csc=csc,
                        ver_info=ver_info,
                        fw_files=fw_files,
                        use_home_csc=use_home_csc,
                        backend=backend,
                        safety_notes=safety.notes,
                        safety_warnings=safety.warnings,
                        auto_adb_reboot_hint=True,
                    )
                    if not confirmed:
                        self._post_ui(lambda: self.var_status.set("已取消刷机（已下载的四件套已保存在本地目录）"))
                        return
                    self._post_ui(lambda: self.var_status.set("正在通过 ADB 自动重启手机进入挖煤模式..."))
                    self._run_adb(["-s", adb_info.serial, "reboot", "download"], timeout=20)
                else:
                    unverified_warn = list(safety.warnings)
                    if not adb_info:
                        unverified_warn.append(
                            "当前未通过开机 ADB 读机，无法自动核验手机电量与 BL 位（救砖可忽略；正常开机状态建议先点「ADB 读机并存档」）。"
                        )
                    confirmed = self._confirm_flash_from_worker(
                        mode_title=mode_title,
                        model=model,
                        csc=csc,
                        ver_info=ver_info,
                        fw_files=fw_files,
                        use_home_csc=use_home_csc,
                        backend=backend,
                        safety_notes=safety.notes,
                        safety_warnings=unverified_warn,
                        auto_adb_reboot_hint=False,
                    )
                    if not confirmed:
                        self._post_ui(lambda: self.var_status.set("已取消刷机（已下载的四件套已保存在本地目录）"))
                        return

                self._execute_flash(fw_files=fw_files, target_model=model, backend=backend, auto_reboot=auto_reboot)
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _start_download_monitor(
        self,
        out_dir: Path,
        stop_event: threading.Event,
        model: str,
        pda: str,
        total_parts: int,
    ) -> threading.Thread:
        """轮询下载目录中的 .tar.md5/.part 文件大小，在非终端管道模式下实时展示进度与速率。"""

        def monitor() -> None:
            started_at = time.monotonic()
            initial = scan_download_progress(out_dir)
            announced_done = {name for _, name, _ in initial.completed_files}
            samples: deque[tuple[float, int]] = deque([(started_at, initial.total_bytes)], maxlen=6)

            while not stop_event.wait(0.5):
                snap = scan_download_progress(out_dir)
                now = time.monotonic()
                elapsed = format_duration(now - started_at)

                if samples and snap.total_bytes < samples[-1][1]:
                    samples.clear()
                samples.append((now, snap.total_bytes))

                speed_bps = 0.0
                if len(samples) >= 2:
                    dt = samples[-1][0] - samples[0][0]
                    db = samples[-1][1] - samples[0][1]
                    if dt > 0 and db > 0:
                        speed_bps = db / dt

                current_done_names = {name for _, name, _ in snap.completed_files}
                announced_done &= current_done_names
                for tag, name, size in snap.completed_files:
                    if name not in announced_done:
                        announced_done.add(name)
                        msg = f"[下载完成] {tag} ({format_bytes(size)}) — {name}"
                        self._post_ui(lambda m=msg: self._append_log(m))

                done_cnt = len(snap.completed_files)
                total_str = format_bytes(snap.total_bytes)
                speed_str = format_speed(speed_bps)

                if snap.active_parts:
                    cur_tag, _, cur_size = snap.active_parts[0]
                    status_text = (
                        f"步骤 2/4：下载中 [{done_cnt}/{total_parts} 完成] "
                        f"当前 {cur_tag} ({format_bytes(cur_size)}) | 合计 {total_str} | 速度 {speed_str} | 已耗时 {elapsed}"
                    )
                elif done_cnt > 0:
                    done_tags = "/".join(tag for tag, _, _ in snap.completed_files)
                    tail = "正在收尾..." if done_cnt >= total_parts else f"速度 {speed_str}"
                    status_text = (
                        f"步骤 2/4：下载中 [{done_cnt}/{total_parts} 完成: {done_tags}] "
                        f"| 合计 {total_str} | {tail} | 已耗时 {elapsed}"
                    )
                else:
                    status_text = f"步骤 2/4：正在连接服务器并准备下载 {model} ({pda})... | 已耗时 {elapsed}"

                self._post_ui(lambda s=status_text: self.var_status.set(s))
                if snap.total_bytes > 0:
                    active_hint = (
                        f" | 当前 {snap.active_parts[0][0]} ({format_bytes(snap.active_parts[0][2])})"
                        if snap.active_parts
                        else ""
                    )
                    log_line = (
                        f"[下载进度] {done_cnt}/{total_parts} 完成 | 合计 {total_str} | 速度 {speed_str}{active_hint} | 已耗时 {elapsed}"
                    )
                    self._post_ui(lambda l=log_line: self._append_log(l, replace_last=True))

        thread = threading.Thread(target=monitor, daemon=True)
        thread.start()
        return thread

    def _run_verify_md5_with_progress(self, fw_files: FirmwareFiles, step_prefix: str) -> int:
        """执行 samloader verify-md5，并通过进程 I/O 读取字节数实时展示校验进度与耗时。"""
        files = fw_files.all_files()
        total_bytes = 0
        for path in files:
            try:
                total_bytes += path.stat().st_size
            except OSError:
                pass
        total_str = format_bytes(total_bytes)
        self._post_ui(lambda: self.var_status.set(f"{step_prefix}：正在校验四件套 MD5 完整性（共 {total_str}）..."))
        self._post_ui(lambda: self._append_log(f"[MD5 校验] 开始校验 {len(files)} 个固件包（共 {total_str}）..."))
        self._post_ui(lambda: self.progress.configure(mode="indeterminate"))
        self._post_ui(lambda: self.progress.start(12))

        stop_evt = threading.Event()
        started_at = time.monotonic()

        def monitor() -> None:
            samples: deque[tuple[float, int]] = deque(maxlen=6)
            while not stop_evt.wait(0.5):
                now = time.monotonic()
                elapsed = format_duration(now - started_at)
                pid = self.runner.current_pid if self.runner else None
                io = get_process_io_bytes(pid) if pid else None
                if io and total_bytes > 0 and io[0] > 0:
                    read_bytes = min(io[0], total_bytes)
                    samples.append((now, io[0]))
                    speed_bps = 0.0
                    if len(samples) >= 2:
                        dt = samples[-1][0] - samples[0][0]
                        db = samples[-1][1] - samples[0][1]
                        if dt > 0 and db > 0:
                            speed_bps = db / dt
                    pct = min(99.0, (io[0] / total_bytes) * 100.0)
                    speed_str = format_speed(speed_bps)
                    status_text = (
                        f"{step_prefix}：MD5 校验中 {pct:.0f}% ({format_bytes(read_bytes)} / {total_str}) "
                        f"| 速率 {speed_str} | 已耗时 {elapsed}"
                    )
                    log_line = (
                        f"[MD5 进度] {pct:.0f}% | 已读 {format_bytes(read_bytes)} / {total_str} "
                        f"| 速率 {speed_str} | 已耗时 {elapsed}"
                    )
                    self._post_ui(lambda p=pct: self._set_progress(p))
                    self._post_ui(lambda s=status_text: self.var_status.set(s))
                    self._post_ui(lambda l=log_line: self._append_log(l, replace_last=True))
                else:
                    self._post_ui(
                        lambda e=elapsed: self.var_status.set(f"{step_prefix}：正在校验四件套 MD5 完整性（共 {total_str}）| 已耗时 {e}")
                    )

        mon_thread = threading.Thread(target=monitor, daemon=True)
        mon_thread.start()
        try:
            code, _ = self._run_samloader(["verify-md5", *[str(p) for p in files]])
        finally:
            stop_evt.set()
            mon_thread.join(timeout=1.5)

        if code == 0 and not self._check_cancelled():
            elapsed = format_duration(time.monotonic() - started_at)
            self._post_ui(lambda: self._set_progress(100))
            self._post_ui(lambda e=elapsed: self._append_log(f"[MD5 校验] 四件套完整性校验通过（耗时 {e}）。"))
        return code

    def _on_flash_local(self) -> None:
        if not self.runner:
            return
        chosen = filedialog.askdirectory(
            title="选择包含 BL/AP/CP/CSC (.tar.md5) 的固件目录",
            initialdir=self.var_save_root.get() or str(app_base_dir()),
        )
        if not chosen:
            return

        folder = Path(chosen)
        use_home_csc = self.var_csc_mode.get() == "home_csc"
        fw_files = find_firmware_files(folder, use_home_csc)
        missing = fw_files.missing_names(use_home_csc)
        if missing:
            messagebox.showerror("未找到完整四件套", f"目录：{folder}\n\n缺少：{', '.join(missing)}")
            return

        verify_md5 = self.var_verify_md5.get()
        auto_reboot = self.var_auto_reboot.get()
        backend = self.var_usb_backend.get()

        def worker() -> None:
            try:
                if verify_md5:
                    code = self._run_verify_md5_with_progress(fw_files, step_prefix="本地刷前校验")
                    if self._check_cancelled():
                        return
                    if code != 0:
                        self._post_ui(lambda: self.var_status.set("本地固件 MD5 校验失败，已中止刷机"))
                        return

                confirmed = self._confirm_flash_from_worker(
                    mode_title="本地目录直接刷机",
                    model=folder.name,
                    csc="本地包",
                    ver_info=None,
                    fw_files=fw_files,
                    use_home_csc=use_home_csc,
                    backend=backend,
                    safety_notes=["已通过本地 MD5 校验" if verify_md5 else "未启用 MD5 校验"],
                    safety_warnings=[],
                    auto_adb_reboot_hint=False,
                )
                if not confirmed:
                    self._post_ui(lambda: self.var_status.set("已取消本地刷机"))
                    return

                self._execute_flash(fw_files=fw_files, target_model="", backend=backend, auto_reboot=auto_reboot)
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _confirm_flash_from_worker(
        self,
        mode_title: str,
        model: str,
        csc: str,
        ver_info: Optional[FirmwareVersionInfo],
        fw_files: FirmwareFiles,
        use_home_csc: bool,
        backend: str,
        safety_notes: List[str],
        safety_warnings: List[str],
        auto_adb_reboot_hint: bool,
    ) -> bool:
        wipe_tip = (
            "数据分区：HOME_CSC（保留数据与已装应用）"
            if use_home_csc
            else "数据分区：CSC（将清空手机全部数据！请确认已提前做好备份）"
        )
        ver_line = f"目标版本：{ver_info.pda}（BL位：{ver_info.bl_display}）\n" if ver_info else "目标版本：本地目录四件套\n"
        notes_block = "\n".join(f"  ✓ {n}" for n in safety_notes[:4])
        warn_block = ("\n⚠ 警告：\n" + "\n".join(f"  ! {w}" for w in safety_warnings) + "\n") if safety_warnings else ""
        step_hint = (
            "点击「是」后将通过 ADB 自动把手机重启进挖煤模式并立即开始刷入，全程切勿拔线！"
            if auto_adb_reboot_hint
            else "点击「是」后程序将等待已进入挖煤模式（Download Mode）的手机立即开刷，全程切勿拔线！"
        )

        assert fw_files.bl and fw_files.ap and fw_files.cp and fw_files.csc
        summary = (
            f"操作模式：{mode_title}\n"
            f"目标型号：{model} ({csc})\n"
            f"{ver_line}"
            f"{wipe_tip}\n"
            f"USB 后端：{backend}\n\n"
            f"安全闸检查结果：\n{notes_block}\n"
            f"{warn_block}\n"
            f"将刷入四件套：\n"
            f"  • BL : {fw_files.bl.name}\n"
            f"  • AP : {fw_files.ap.name}\n"
            f"  • CP : {fw_files.cp.name}\n"
            f"  • CSC: {fw_files.csc.name}\n\n"
            f"{step_hint}"
        )
        return self._ask_yes_no_from_worker("刷机前最终安全确认", summary, icon="warning")

    def _execute_flash(
        self,
        fw_files: FirmwareFiles,
        target_model: str,
        backend: str,
        auto_reboot: bool,
    ) -> None:
        assert fw_files.bl and fw_files.ap and fw_files.cp and fw_files.csc

        # 开刷前若挖煤设备已连接，尝试读取 detect --json 再做一次硬件型号防错核对
        if target_model:
            d_code, d_out = self._run_samloader(["--usb-backend", backend, "detect", "--json"])
            if d_code == 0:
                d_info = parse_detect_json(d_out)
                dl_model, _ = extract_detect_device_info(d_info)
                if dl_model:
                    compat, _, msg = validate_hardware_compatibility(dl_model, target_model)
                    if not compat:
                        self._post_ui(lambda m=msg: self._append_log(f"[挖煤机型二次硬拦截] {m}"))
                        self._post_ui(lambda: self.var_status.set("已拦截：挖煤检测到的真实机型与目标固件不匹配！"))
                        self._post_ui(lambda m=msg: messagebox.showerror("挖煤机型不匹配拦截", m))
                        return

        total_fw_bytes = 0
        for p in fw_files.all_files():
            try:
                total_fw_bytes += p.stat().st_size
            except OSError:
                pass
        total_fw_str = format_bytes(total_fw_bytes)

        self._post_ui(lambda: self.var_status.set(f"步骤 4/4：正在等待挖煤设备连接并刷入固件（共 {total_fw_str}，切勿拔线）..."))
        self._post_ui(lambda: self._set_device_badge("等待挖煤并刷写中...", False))
        self._post_ui(lambda: self.progress.configure(mode="indeterminate"))
        self._post_ui(lambda: self.progress.start(12))

        # 界面已完成刷前最终确认，传递 --force 允许非交互管道模式刷入含 userdata 的 CSC 包
        flash_args = [
            "--usb-backend",
            backend,
            "flash",
            "--wait",
            "--force",
            "-b",
            str(fw_files.bl),
            "-a",
            str(fw_files.ap),
            "-c",
            str(fw_files.cp),
            "-s",
            str(fw_files.csc),
        ]
        if not auto_reboot:
            flash_args.append("--no-reboot")

        self.flashing_now = True
        got_flash_activity = threading.Event()
        flash_stop = threading.Event()
        flash_state_lock = threading.Lock()
        flash_state: dict = {
            "phase": "waiting",
            "hint": "等待挖煤连接与刷前校验...",
            "io_baseline": None,
            "explicit_pct": None,
            "announced_notes": set(),
        }
        flash_started_at = time.monotonic()

        def on_wait_timeout() -> None:
            if not got_flash_activity.is_set() and self.flashing_now:
                self._post_ui(
                    lambda: self._append_log(
                        "[等待挖煤超过 35 秒排查提示] 仍未进入刷写通信！请依次检查：\n"
                        "  1. 若刚点击开刷，samloader 会先做十几秒内部校验再握手，请再稍等片刻；\n"
                        "  2. 确认手机屏幕已进入蓝绿色 Download Mode 界面；\n"
                        "  3. 如长时间无响应，可换主板后置 USB 口/原装线，或停止后切换 USB 后端（vcom ↔ nusb）重试。"
                    )
                )

        def flash_monitor() -> None:
            samples: deque[tuple[float, int]] = deque(maxlen=6)
            while not flash_stop.wait(1.0):
                now = time.monotonic()
                elapsed = format_duration(now - flash_started_at)
                pid = self.runner.current_pid if self.runner else None
                io = get_process_io_bytes(pid) if pid else None

                with flash_state_lock:
                    phase = str(flash_state["phase"])
                    hint = str(flash_state["hint"])
                    explicit_pct = flash_state["explicit_pct"]
                    baseline = flash_state["io_baseline"]
                    if phase == "flashing" and baseline is None and io is not None:
                        flash_state["io_baseline"] = io
                        baseline = io

                if phase == "flashing":
                    pct: Optional[float] = explicit_pct
                    transferred = 0
                    speed_bps = 0.0
                    if io is not None and baseline is not None:
                        delta_read = max(0, io[0] - baseline[0])
                        delta_write = max(0, io[1] - baseline[1])
                        transferred = max(delta_write, delta_read)
                        if samples and transferred < samples[-1][1]:
                            samples.clear()
                        samples.append((now, transferred))
                        if len(samples) >= 2:
                            dt = samples[-1][0] - samples[0][0]
                            db = samples[-1][1] - samples[0][1]
                            if dt > 0 and db > 0:
                                speed_bps = db / dt
                        if pct is None and total_fw_bytes > 0 and delta_read > 0:
                            pct = min(99.0, (delta_read / total_fw_bytes) * 100.0)

                    speed_str = format_speed(speed_bps)
                    if pct is not None:
                        self._post_ui(lambda p=pct: self._set_progress(p))
                        status_text = (
                            f"步骤 4/4：刷写分区中 ~{pct:.0f}% | 已传输 {format_bytes(transferred)} / {total_fw_str} "
                            f"| 速率 {speed_str} | 已耗时 {elapsed}（切勿拔线）"
                        )
                        log_line = (
                            f"[刷写进度] ~{pct:.0f}% | 已传输 {format_bytes(transferred)} / {total_fw_str} "
                            f"| 速率 {speed_str} | 已耗时 {elapsed}（请同步看手机进度条，全程切勿拔线）"
                        )
                    else:
                        status_text = f"步骤 4/4：{hint} | 已耗时 {elapsed}（请同步看手机进度条，切勿拔线）"
                        log_line = f"[刷写进行中] {hint} | 已耗时 {elapsed}（大分区耗时约 2~5 分钟，全程切勿拔线）"
                    self._post_ui(lambda s=status_text: self.var_status.set(s))
                    self._post_ui(lambda l=log_line: self._append_log(l, replace_last=True))
                elif phase == "waiting" and io is not None and io[0] > 0 and total_fw_bytes > 0:
                    pre_read = min(io[0], total_fw_bytes)
                    pre_pct = min(99.0, (io[0] / total_fw_bytes) * 100.0)
                    status_text = (
                        f"步骤 4/4：刷前内核校验中 {pre_pct:.0f}% ({format_bytes(pre_read)} / {total_fw_str}) "
                        f"| 已耗时 {elapsed}（完成后自动握手刷入）"
                    )
                    self._post_ui(lambda s=status_text: self.var_status.set(s))
                else:
                    self._post_ui(lambda h=hint, e=elapsed: self.var_status.set(f"步骤 4/4：{h} | 已耗时 {e}（切勿拔线）"))

        watchdog = threading.Timer(35.0, on_wait_timeout)
        watchdog.daemon = True
        watchdog.start()
        mon_thread = threading.Thread(target=flash_monitor, daemon=True)
        mon_thread.start()

        try:
            assert self.runner is not None
            self._post_ui(lambda: self._append_log(f"> samloader {' '.join(flash_args)}"))

            def on_flash_line(line: str, is_cr: bool) -> None:
                if "waiting" not in line.lower():
                    got_flash_activity.set()
                self._post_ui(lambda l=line, cr=is_cr: self._append_log(l, replace_last=cr))
                phase_key, cn_hint, extra_note = explain_samloader_flash_line(line)
                if phase_key or cn_hint or extra_note:
                    should_emit_note = False
                    with flash_state_lock:
                        if phase_key:
                            prev_phase = flash_state["phase"]
                            flash_state["phase"] = phase_key
                            if phase_key == "flashing" and prev_phase != "flashing":
                                pid = self.runner.current_pid if self.runner else None
                                flash_state["io_baseline"] = get_process_io_bytes(pid) if pid else None
                        if cn_hint:
                            flash_state["hint"] = cn_hint
                        if extra_note and extra_note not in flash_state["announced_notes"]:
                            flash_state["announced_notes"].add(extra_note)
                            should_emit_note = True
                    if cn_hint:
                        elapsed = format_duration(time.monotonic() - flash_started_at)
                        self._post_ui(lambda h=cn_hint, e=elapsed: self.var_status.set(f"步骤 4/4：{h} | 已耗时 {e}（切勿拔线）"))
                    if should_emit_note and extra_note:
                        self._post_ui(lambda n=extra_note: self._append_log(n))

            def on_flash_progress(pct: Optional[float]) -> None:
                if pct is None:
                    return
                got_flash_activity.set()
                with flash_state_lock:
                    flash_state["explicit_pct"] = pct
                self._post_ui(lambda p=pct: self._set_progress(p))

            code, out = self.runner.run(
                flash_args,
                on_line=on_flash_line,
                on_progress=on_flash_progress,
            )
        finally:
            watchdog.cancel()
            flash_stop.set()
            mon_thread.join(timeout=2.0)
            self.flashing_now = False

        if self._check_cancelled():
            return

        if code == 0:
            elapsed = format_duration(time.monotonic() - flash_started_at)
            self._post_ui(lambda: self._set_progress(100))
            self._post_ui(lambda: self._set_device_badge("刷机已完成 · 可安全拔线", True))
            if auto_reboot:
                done_status = f"刷机成功（耗时 {elapsed}）！现在可以安全拔掉数据线，手机正在自动重启（首次开机约 3–5 分钟）。"
                done_log = f"[刷机完成] 固件已全部写入并结束会话（耗时 {elapsed}），现在可以安全拔掉数据线！手机正在自动重启，首次开机约 3–5 分钟。"
                done_dialog = (
                    f"固件刷入成功（总耗时 {elapsed}）！\n\n"
                    "现在可以安全拔掉数据线了。\n"
                    "手机正在自动重启，首次开机耗时约 3–5 分钟（停在 Samsung Logo 属正常现象），请耐心等待进入桌面。"
                )
            else:
                done_status = f"刷机成功（耗时 {elapsed}）！现在可以安全拔掉数据线，长按「音量减 + 电源键」约 7 秒手动重启。"
                done_log = f"[刷机完成] 固件已全部写入并结束会话（耗时 {elapsed}），现在可以安全拔掉数据线！（未勾选自动重启，请长按音量减 + 电源键约 7 秒重启）"
                done_dialog = (
                    f"固件刷入成功（总耗时 {elapsed}）！\n\n"
                    "现在可以安全拔掉数据线了。\n"
                    "由于未勾选「刷完自动重启」，请长按手机「音量减 + 电源键」约 7 秒手动重启进入系统。"
                )
            self._post_ui(lambda l=done_log: self._append_log(l))
            self._post_ui(lambda s=done_status: self.var_status.set(s))
            self._post_ui(lambda d=done_dialog: messagebox.showinfo("刷机完成 — 可安全拔线", d))
        else:
            err_lines = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
            err_detail = err_lines[-1] if err_lines else "未知错误"
            self._post_ui(lambda d=err_detail: self.var_status.set(f"刷机未完成：{d}"))
            self._post_ui(
                lambda d=err_detail: messagebox.showerror(
                    "刷机未完成",
                    f"刷入过程中返回错误：\n{d}\n\n"
                    "安全提示：只要手机还能进入蓝绿挖煤界面（Download Mode），就不会真变砖！\n"
                    "排查步骤：\n"
                    "1. 检查手机屏幕红字是否提示 SW REV CHECK FAIL（BL 不可降级）；\n"
                    "2. 换一根原装数据线、插主板后置 USB 口或切换 USB 后端（vcom / nusb）；\n"
                    "3. 可直接点「一键还原原厂 / 紧急救砖」重刷官方包恢复开机。",
                )
            )

    # ========================= 免 Root 工具箱 & 改 CSC =========================

    def _on_change_csc(self) -> None:
        if not self.runner:
            return
        code_str = extract_csc_code(self.var_change_csc_code.get())
        if len(code_str) != 3 or not code_str.isalnum():
            messagebox.showwarning("CSC 代码无效", "请选择或输入 3 位三星 CSC 代码，例如 XAA、TMB、VZW、ATT。")
            return
        if not messagebox.askyesno(
            "修改 CSC 销售码确认",
            f"将通过 samloader-rs 原生接口把挖煤模式设备的 CSC 销售码设置为：{code_str}\n\n"
            f"前提：\n"
            f"1. 手机需已进入 Download Mode（挖煤模式）并连线；\n"
            f"2. 当前刷入的固件多区包（如 OYM/OYN）必须支持 {code_str}。\n\n"
            f"确定继续吗？",
            icon="warning",
        ):
            return
        backend = self.var_usb_backend.get()

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set(f"正在等待挖煤设备连接并写入 CSC 销售码：{code_str}..."))
                code, _ = self._run_samloader(["--usb-backend", backend, "flash", "--wait", "--csc-code", code_str])
                if self._check_cancelled():
                    return
                if code == 0:
                    self._post_ui(lambda: self._set_device_badge("CSC 写入完成 · 可安全拔线", True))
                    self._post_ui(lambda: self.var_status.set(f"CSC 销售码已修改为 {code_str}！现在可以安全拔掉数据线，手机重启后生效。"))
                    self._post_ui(
                        lambda: messagebox.showinfo(
                            "修改完成 — 可安全拔线",
                            f"CSC 销售码已成功写入为 {code_str}！\n\n现在可以安全拔掉数据线，等待手机重启生效即可。",
                        )
                    )
                else:
                    self._post_ui(lambda: self.var_status.set("修改 CSC 失败，请查看日志详情"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _require_adb_online_serial(self) -> Optional[str]:
        if not self.adb:
            self._post_ui(lambda: messagebox.showerror("缺少 ADB", "未找到内置 adb.exe。"))
            return None
        info, msg = self.adb.read_device_info()
        if not info or info.state != "device":
            self._post_ui(lambda m=msg: self._append_log(f"[ADB] {m}"))
            self._post_ui(lambda m=msg: self.var_status.set(m))
            self._post_ui(lambda m=msg: messagebox.showwarning("未连接 ADB 设备", m))
            return None
        self._apply_adb_device_info(info, force_save_profile=False)
        return info.serial

    def _set_shizuku_banner(self, text: str, running: bool) -> None:
        self.var_shizuku_status.set(f"Shizuku 状态：{text}")
        self.lbl_shizuku.configure(
            bg=COLOR_SUCCESS_BG if running else COLOR_WARN_BG,
            fg=COLOR_SUCCESS if running else COLOR_WARN_FG,
        )

    def _on_check_shizuku(self) -> None:
        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set("正在检测手机 Shizuku 安装与运行状态..."))
                serial = self._require_adb_online_serial()
                if not serial or not self.adb:
                    return
                _, running, msg = self.adb.check_shizuku_status(serial)
                self._post_ui(lambda m=msg, r=running: self._set_shizuku_banner(m, r))
                self._post_ui(lambda m=msg: self._append_log(f"[Shizuku] {m}"))
                self._post_ui(lambda m=msg: self.var_status.set(m))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_activate_shizuku(self) -> None:
        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set("正在通过 ADB 一键激活 Shizuku 服务..."))
                serial = self._require_adb_online_serial()
                if not serial or not self.adb:
                    return
                ok, msg = self.adb.activate_shizuku(
                    serial,
                    on_line=lambda line, is_cr: self._post_ui(lambda l=line, cr=is_cr: self._append_log(l, replace_last=cr)),
                )
                self._post_ui(lambda m=msg, r=ok: self._set_shizuku_banner(m, r))
                self._post_ui(lambda m=msg: self._append_log(f"[Shizuku] {m}"))
                self._post_ui(lambda m=msg: self.var_status.set(m))
                if ok:
                    self._post_ui(lambda m=msg: messagebox.showinfo("Shizuku 激活成功", f"{m}\n\n现在可以拔线使用（重启手机前持续有效）。"))
                else:
                    self._post_ui(lambda m=msg: messagebox.showwarning("Shizuku 未激活", m))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_enable_tcpip(self) -> None:
        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set("正在开启无线 ADB 调试端口 (5555)..."))
                serial = self._require_adb_online_serial()
                if not serial:
                    return
                code, _ = self._run_adb(["-s", serial, "tcpip", "5555"])
                self._post_ui(lambda: self.var_status.set("已开启无线 ADB (端口 5555)" if code == 0 else "开启失败，请查看日志"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_inspect_csc(self) -> None:
        props = [
            "ro.product.model",
            "ro.build.PDA",
            "ro.bootloader",
            "ro.build.display.id",
            "ro.build.version.release",
            "ro.build.version.security_patch",
            "ro.csc.sales_code",
            "persist.omc.sales_code",
            "ro.csc.omcnw_code",
            "ro.boot.carrierid",
            "mdc.sys.omc_etcpath",
            "gsm.sim.operator.alpha",
            "gsm.operator.alpha",
        ]

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set("正在读取 CSC / 运营商与系统属性..."))
                serial = self._require_adb_online_serial()
                if not serial or not self.adb:
                    return
                self._post_ui(lambda: self._append_log("=== 手机 CSC / 运营商与固件属性 ==="))
                for prop in props:
                    val = self.adb._getprop(serial, prop)
                    if val:
                        self._post_ui(lambda p=prop, v=val: self._append_log(f"  {p} = {v}"))
                self._post_ui(lambda: self.var_status.set("CSC 与运营商属性读取完成，请查看底部日志"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_export_device_snapshot(self) -> None:
        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set("正在导出设备软硬件信息快照..."))
                serial = self._require_adb_online_serial()
                if not serial:
                    return
                code, out = self._run_adb(["-s", serial, "shell", "getprop"], timeout=25)
                if code != 0:
                    self._post_ui(lambda: self.var_status.set("导出失败，请查看日志"))
                    return
                model_tag = (self.connected_adb_info.model if self.connected_adb_info else "Samsung") or "Samsung"
                ts = datetime.now().strftime("%Y%m%d_%H%M%S")
                out_path = backup_dir() / f"device_snapshot_{model_tag}_{ts}.txt"
                out_path.write_text(out, encoding="utf-8")
                self._post_ui(lambda p=out_path: self._append_log(f"设备属性快照已保存：{p}"))
                self._post_ui(lambda p=out_path: self.var_status.set(f"快照已导出：{p.name}"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_install_apk(self) -> None:
        apk = filedialog.askopenfilename(title="选择要安装的 APK 文件", filetypes=[("Android 应用安装包", "*.apk")])
        if not apk:
            return

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set(f"正在安装 APK：{Path(apk).name}..."))
                serial = self._require_adb_online_serial()
                if not serial:
                    return
                code, _ = self._run_adb(["-s", serial, "install", "-r", apk], timeout=120)
                self._post_ui(lambda: self.var_status.set(f"APK 安装成功：{Path(apk).name}" if code == 0 else "APK 安装失败"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_set_anim_scale(self, scale: str) -> None:
        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set(f"正在调整系统动画倍率为 {scale}x..."))
                serial = self._require_adb_online_serial()
                if not serial:
                    return
                ok_all = True
                for key in ("window_animation_scale", "transition_animation_scale", "animator_duration_scale"):
                    c, _ = self._run_adb(["-s", serial, "shell", "settings", "put", "global", key, scale])
                    ok_all = ok_all and (c == 0)
                self._post_ui(lambda: self.var_status.set(f"动画倍率已设为 {scale}x（即时生效）" if ok_all else "部分参数设置失败"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_adb_reboot(self, mode: str) -> None:
        label = {"": "普通重启", "recovery": "重启到 Recovery", "download": "重启到挖煤模式 (Download Mode)"}.get(mode, mode)
        if not messagebox.askyesno("确认重启", f"确定通过 ADB 将手机执行「{label}」吗？"):
            return

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set(f"正在执行 ADB {label}..."))
                serial = self._require_adb_online_serial()
                if not serial:
                    return
                args = ["-s", serial, "reboot"] + ([mode] if mode else [])
                code, _ = self._run_adb(args, timeout=20)
                self._post_ui(lambda: self.var_status.set(f"已发送「{label}」指令" if code == 0 else f"ADB {label} 失败"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_disable_pkg(self) -> None:
        pkg = self.var_pkg_name.get().strip()
        if not pkg or " " in pkg:
            messagebox.showwarning("包名无效", "请输入合法的 Android 应用包名。")
            return
        if not messagebox.askyesno("停用确认", f"将对当前用户安全停用（冻结）以下应用：\n{pkg}\n\n（随时可点「恢复」找回）"):
            return

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set(f"正在停用应用：{pkg}..."))
                serial = self._require_adb_online_serial()
                if not serial:
                    return
                code, _ = self._run_adb(["-s", serial, "shell", "pm", "disable-user", "--user", "0", pkg])
                self._post_ui(lambda: self.var_status.set(f"已停用：{pkg}" if code == 0 else f"停用失败：{pkg}"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_enable_pkg(self) -> None:
        pkg = self.var_pkg_name.get().strip()
        if not pkg or " " in pkg:
            messagebox.showwarning("包名无效", "请输入要恢复的 Android 应用包名。")
            return

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set(f"正在恢复应用：{pkg}..."))
                serial = self._require_adb_online_serial()
                if not serial:
                    return
                code, _ = self._run_adb(["-s", serial, "shell", "pm", "enable", pkg])
                self._post_ui(lambda: self.var_status.set(f"已恢复：{pkg}" if code == 0 else f"恢复失败：{pkg}"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_list_pkgs(self, flag: str) -> None:
        title = "已停用应用列表" if flag == "-d" else "第三方应用列表"

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set(f"正在获取{title}..."))
                serial = self._require_adb_online_serial()
                if not serial:
                    return
                self._post_ui(lambda: self._append_log(f"=== {title} ==="))
                code, _ = self._run_adb(["-s", serial, "shell", "pm", "list", "packages", flag], timeout=25)
                self._post_ui(lambda: self.var_status.set(f"{title}已输出到日志" if code == 0 else f"获取{title}失败"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_run_custom_shell(self) -> None:
        raw = self.var_custom_adb.get().strip()
        if not raw:
            return
        try:
            parts = shlex.split(raw)
        except ValueError as exc:
            messagebox.showwarning("命令语法错误", str(exc))
            return

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set(f"正在执行 adb shell {raw}..."))
                serial = self._require_adb_online_serial()
                if not serial:
                    return
                code, _ = self._run_adb(["-s", serial, "shell", *parts], timeout=30)
                self._post_ui(lambda: self.var_status.set("命令执行完成" if code == 0 else f"命令退出码：{code}"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _check_cancelled(self) -> bool:
        if (self.runner and self.runner.is_cancelled) or (self.adb and self.adb.is_cancelled):
            self._post_ui(lambda: self.var_status.set("任务已被用户停止"))
            return True
        return False

    def _on_close(self) -> None:
        if self.flashing_now:
            if not messagebox.askyesno(
                "严禁中途退出警告",
                "正在向手机写入系统底层分区！强行关闭程序极易导致系统损坏无法开机！\n\n确定仍要强行终止并退出吗？",
                icon="error",
            ):
                return
            if self.runner:
                self.runner.cancel()
        elif self.busy:
            if not messagebox.askyesno("退出确认", "当前有任务正在运行，确定要停止并退出吗？"):
                return
            if self.runner:
                self.runner.cancel()
            if self.adb:
                self.adb.cancel()
        self.root.destroy()


def main() -> None:
    enable_windows_dpi_awareness()
    root = tk.Tk()
    SamsungU1FlasherApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
