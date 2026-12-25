# -*- coding: utf-8 -*-
"""三星美版 U1 一键刷机工具（Windows GUI v1.1.0）。

包含两大功能模块：
1. U1 刷机与连接检测：Windows 三星驱动检测、ADB 自动读机与 BL 防降级比对、
   U → U1 固件查询、流式下载校验与一键挖煤线刷。
2. 免 Root 工具箱：一键激活 Shizuku 服务、安全停用/恢复软件、CSC 详情、
   动画提速、APK 安装、无线 ADB 及自定义 ADB Shell。
"""

from __future__ import annotations

import ctypes
import os
import queue
import shlex
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable, List, Optional

from core import (
    COMMON_U1_CSCS,
    AdbClient,
    AdbDeviceInfo,
    FirmwareFiles,
    FirmwareVersionInfo,
    SamloaderRunner,
    app_base_dir,
    compare_bl_levels,
    find_firmware_files,
    inspect_windows_samsung_drivers,
    locate_adb_exe,
    locate_samloader_exe,
    normalize_model,
    parse_detect_json,
    parse_firmware_versions,
)


APP_TITLE = "三星美版 U1 一键刷机与免 Root 工具箱 (SamsungU1Flasher)"
APP_VERSION = "v1.1.0"

COLOR_BG = "#F3F6FA"
COLOR_CARD = "#FFFFFF"
COLOR_BORDER = "#DCE3EE"
COLOR_PRIMARY = "#1428A0"
COLOR_PRIMARY_HOVER = "#1E3AC8"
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
        self.root.geometry("980x810")
        self.root.minsize(900, 720)
        self.root.configure(bg=COLOR_BG)

        self.ui_queue: queue.Queue[Callable[[], None]] = queue.Queue()
        self.samloader_exe = locate_samloader_exe()
        self.adb_exe = locate_adb_exe()
        self.runner = SamloaderRunner(self.samloader_exe) if self.samloader_exe else None
        self.adb = AdbClient(self.adb_exe) if self.adb_exe else None

        self.busy = False
        self.flashing_now = False
        self.versions: List[FirmwareVersionInfo] = []
        self.connected_adb_info: Optional[AdbDeviceInfo] = None
        self._last_line_was_cr = False

        # 表单变量
        self.var_model_input = tk.StringVar(value="SM-F936U")
        self.var_auto_u1 = tk.BooleanVar(value=True)
        self.var_csc = tk.StringVar(value="XAA")
        self.var_list_all = tk.BooleanVar(value=False)
        self.var_selected_version = tk.StringVar(value="")
        self.var_csc_mode = tk.StringVar(value="csc")  # csc | home_csc
        self.var_verify_md5 = tk.BooleanVar(value=True)
        self.var_auto_reboot = tk.BooleanVar(value=True)
        self.var_force_redownload = tk.BooleanVar(value=False)
        self.var_usb_backend = tk.StringVar(value="vcom")
        self.var_threads = tk.StringVar(value="8")
        self.var_save_root = tk.StringVar(value=str(app_base_dir() / "firmware"))
        self.var_status = tk.StringVar(value="就绪：可先点「一键全面检测」或直接输入型号刷入 U1")
        self.var_device_badge = tk.StringVar(value="设备状态：未检测")

        # 连接检测展示变量
        self.var_driver_summary = tk.StringVar(value="驱动 / 端口：尚未检测")
        self.var_adb_summary = tk.StringVar(value="开机 ADB：尚未读取（开机打开 USB 调试插线后可自动读型号与 BL 位）")

        # 免 Root 工具箱变量
        self.var_shizuku_status = tk.StringVar(value="Shizuku 状态：尚未检测（需先在手机安装 Shizuku App 并打开 USB 调试）")
        self.var_pkg_name = tk.StringVar(value="")
        self.var_custom_adb = tk.StringVar(value="getprop ro.csc.sales_code")

        self.interactive_widgets: List[tk.Widget] = []

        self._setup_styles()
        self._build_ui()
        self._bind_events()
        self._update_model_preview()
        self._check_kernels_on_start()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(50, self._drain_ui_queue)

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
        header = tk.Frame(self.root, bg=COLOR_PRIMARY, height=56)
        header.pack(fill="x")
        header.pack_propagate(False)

        tk.Label(
            header,
            text="三星美版 U1 一键刷机工具",
            bg=COLOR_PRIMARY,
            fg="#FFFFFF",
            font=("Microsoft YaHei UI", 13, "bold"),
        ).pack(side="left", padx=16, pady=(10, 0), anchor="n")

        tk.Label(
            header,
            text=f"{APP_VERSION}  |  samloader-rs + ADB 双内核  |  自动 BL 防呆 + Shizuku 免 Root",
            bg=COLOR_PRIMARY,
            fg="#CBD5E1",
            font=("Microsoft YaHei UI", 9),
        ).pack(side="left", padx=(6, 0), pady=(15, 0), anchor="n")

        self.lbl_device_badge = tk.Label(
            header,
            textvariable=self.var_device_badge,
            bg="#1E3A8A",
            fg="#E2E8F0",
            font=("Microsoft YaHei UI", 9),
            padx=10,
            pady=4,
        )
        self.lbl_device_badge.pack(side="right", padx=14, pady=13)

        main = tk.Frame(self.root, bg=COLOR_BG)
        main.pack(fill="both", expand=True, padx=12, pady=10)

        # 上半区：功能选项卡
        self.notebook = ttk.Notebook(main)
        self.notebook.pack(fill="x")

        tab_flash = ttk.Frame(self.notebook, style="Tab.TFrame", padding=(0, 8, 0, 0))
        tab_adb = ttk.Frame(self.notebook, style="Tab.TFrame", padding=(0, 8, 0, 0))
        self.notebook.add(tab_flash, text="  U1 刷机与连接检测  ")
        self.notebook.add(tab_adb, text="  免 Root 工具箱 (Shizuku / ADB)  ")

        self._build_flash_tab(tab_flash)
        self._build_adb_tab(tab_adb)

        # 中间：状态栏 + 进度条 + 停止按钮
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

        # 下半区：统一实时终端日志
        log_card = self._make_card(main, "运行日志（实时输出）", expand=True)
        log_tools = ttk.Frame(log_card, style="Card.TFrame")
        log_tools.pack(fill="x", pady=(2, 4))
        ttk.Label(
            log_tools,
            text="驱动/ADB 读机、Shizuku 激活、固件下载进度、MD5 校验与刷写输出统一显示在下方：",
            style="CardMuted.TLabel",
        ).pack(side="left")
        ttk.Button(log_tools, text="清空日志", command=self._clear_log).pack(side="right", padx=(4, 0))
        ttk.Button(log_tools, text="复制日志", command=self._copy_log).pack(side="right")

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
            height=11,
        )
        scroll = ttk.Scrollbar(log_wrap, orient="vertical", command=self.txt_log.yview)
        self.txt_log.configure(yscrollcommand=scroll.set)
        self.txt_log.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    def _build_flash_tab(self, parent: ttk.Frame) -> None:
        # 卡片 1：常用手机连接检测（驱动 + ADB 自动读机 + 挖煤检测）
        card_conn = self._make_card(parent, "1. 手机连接检测与自动读机")
        conn_btns = ttk.Frame(card_conn, style="Card.TFrame")
        conn_btns.pack(fill="x", pady=(6, 4))

        self._register(
            ttk.Button(conn_btns, text="一键全面检测 (驱动+ADB+挖煤)", style="Action.TButton", command=self._on_full_connection_check)
        ).pack(side="left", padx=(0, 6))
        self._register(
            ttk.Button(conn_btns, text="ADB 读机并自动填型号", command=self._on_adb_read_device)
        ).pack(side="left", padx=(0, 6))
        self._register(
            ttk.Button(conn_btns, text="ADB 重启进挖煤", command=self._on_adb_reboot_download)
        ).pack(side="left", padx=(0, 6))
        self._register(
            ttk.Button(conn_btns, text="检测挖煤设备", command=self._on_detect_download_mode)
        ).pack(side="left", padx=(0, 6))
        self._register(
            ttk.Button(conn_btns, text="Modem 指令进挖煤", command=self._on_samloader_reboot_download)
        ).pack(side="left")

        tk.Label(
            card_conn,
            textvariable=self.var_driver_summary,
            bg=COLOR_CARD,
            fg=COLOR_MUTED,
            font=("Microsoft YaHei UI", 8),
            anchor="w",
        ).pack(fill="x", pady=(2, 0))
        tk.Label(
            card_conn,
            textvariable=self.var_adb_summary,
            bg=COLOR_CARD,
            fg=COLOR_TEXT,
            font=("Consolas", 9),
            anchor="w",
        ).pack(fill="x", pady=(2, 0))

        # 卡片 2：型号与目标 U1 固件
        card_fw = self._make_card(parent, "2. 型号与 U1 目标固件")
        row1 = ttk.Frame(card_fw, style="Card.TFrame")
        row1.pack(fill="x", pady=(6, 4))

        ttk.Label(row1, text="输入型号：", style="Card.TLabel").pack(side="left")
        self.entry_model = ttk.Entry(row1, textvariable=self.var_model_input, width=18, font=("Consolas", 10, "bold"))
        self._register(self.entry_model).pack(side="left", padx=(4, 12))

        ttk.Label(row1, text="区域 CSC：", style="Card.TLabel").pack(side="left")
        self.combo_csc = ttk.Combobox(row1, textvariable=self.var_csc, values=COMMON_U1_CSCS, width=8, font=("Consolas", 10))
        self._register(self.combo_csc).pack(side="left", padx=(4, 12))

        ttk.Checkbutton(
            row1,
            text="自动转为美版无锁 U1 型号",
            variable=self.var_auto_u1,
            style="Card.TCheckbutton",
            command=self._update_model_preview,
        ).pack(side="left", padx=(0, 12))

        ttk.Checkbutton(row1, text="列出历史版本", variable=self.var_list_all, style="Card.TCheckbutton").pack(side="left")

        self.lbl_model_preview = tk.Label(
            card_fw,
            text="",
            bg=COLOR_CARD,
            fg=COLOR_SUCCESS,
            font=("Microsoft YaHei UI", 9, "bold"),
            anchor="w",
        )
        self.lbl_model_preview.pack(fill="x", pady=(2, 0))

        self.lbl_model_warning = tk.Label(
            card_fw,
            text="",
            bg=COLOR_WARN_BG,
            fg=COLOR_WARN_FG,
            font=("Microsoft YaHei UI", 8),
            anchor="w",
            padx=8,
            pady=3,
        )

        row_ver = ttk.Frame(card_fw, style="Card.TFrame")
        row_ver.pack(fill="x", pady=(6, 2))
        ttk.Label(row_ver, text="目标版本：", style="Card.TLabel").pack(side="left")
        self.combo_version = ttk.Combobox(
            row_ver,
            textvariable=self.var_selected_version,
            state="readonly",
            font=("Consolas", 9),
        )
        self.combo_version.pack(side="left", fill="x", expand=True, padx=(4, 8))
        self._register(ttk.Button(row_ver, text="查询 U1 版本", command=self._on_check_update)).pack(side="left")

        self.lbl_bl_tip = tk.Label(
            card_fw,
            text="BL 防回滚提示：先点「ADB 读机」再点「查询 U1 版本」，程序会自动比对手机当前 BL 位与目标固件 BL 位。",
            bg=COLOR_WARN_BG,
            fg=COLOR_WARN_FG,
            font=("Microsoft YaHei UI", 8, "bold"),
            anchor="w",
            padx=8,
            pady=4,
        )
        self.lbl_bl_tip.pack(fill="x", pady=(4, 0))

        # 卡片 3：下载与刷机参数 + 主操作按钮
        card_opt = self._make_card(parent, "3. 刷机参数与一键执行")
        row_csc = ttk.Frame(card_opt, style="Card.TFrame")
        row_csc.pack(fill="x", pady=(5, 3))
        ttk.Label(row_csc, text="数据分区：", style="Card.TLabel").pack(side="left")
        ttk.Radiobutton(
            row_csc,
            text="CSC（清空数据，U 跨刷 U1 强烈推荐）",
            value="csc",
            variable=self.var_csc_mode,
            style="Card.TRadiobutton",
        ).pack(side="left", padx=(6, 14))
        ttk.Radiobutton(
            row_csc,
            text="HOME_CSC（保留数据，仅限 U1 同系升级）",
            value="home_csc",
            variable=self.var_csc_mode,
            style="Card.TRadiobutton",
        ).pack(side="left")

        row_opts = ttk.Frame(card_opt, style="Card.TFrame")
        row_opts.pack(fill="x", pady=(2, 4))
        ttk.Checkbutton(row_opts, text="刷前 MD5 校验", variable=self.var_verify_md5, style="Card.TCheckbutton").pack(side="left", padx=(0, 12))
        ttk.Checkbutton(row_opts, text="刷完自动重启", variable=self.var_auto_reboot, style="Card.TCheckbutton").pack(side="left", padx=(0, 12))
        ttk.Checkbutton(row_opts, text="忽略缓存重下", variable=self.var_force_redownload, style="Card.TCheckbutton").pack(side="left", padx=(0, 14))

        ttk.Label(row_opts, text="USB 后端：", style="Card.TLabel").pack(side="left")
        ttk.Combobox(row_opts, textvariable=self.var_usb_backend, values=["vcom", "nusb"], state="readonly", width=7).pack(side="left", padx=(4, 10))
        ttk.Label(row_opts, text="线程：", style="Card.TLabel").pack(side="left")
        ttk.Combobox(row_opts, textvariable=self.var_threads, values=["4", "8", "12", "16"], state="readonly", width=4).pack(side="left", padx=(4, 10))
        ttk.Label(row_opts, text="保存目录：", style="Card.TLabel").pack(side="left")
        ttk.Entry(row_opts, textvariable=self.var_save_root, font=("Consolas", 8)).pack(side="left", fill="x", expand=True, padx=(4, 4))
        ttk.Button(row_opts, text="浏览", width=5, command=self._on_browse_dir).pack(side="left", padx=(0, 2))
        ttk.Button(row_opts, text="打开", width=5, command=self._on_open_dir).pack(side="left")

        row_actions = tk.Frame(card_opt, bg=COLOR_CARD)
        row_actions.pack(fill="x", pady=(6, 0))

        self.btn_one_click = tk.Button(
            row_actions,
            text="一键下载并刷入 U1",
            bg=COLOR_PRIMARY,
            fg="#FFFFFF",
            activebackground=COLOR_PRIMARY_HOVER,
            activeforeground="#FFFFFF",
            relief="flat",
            cursor="hand2",
            font=("Microsoft YaHei UI", 10, "bold"),
            padx=18,
            pady=6,
            command=self._on_one_click_flash,
        )
        self._register(self.btn_one_click).pack(side="left", padx=(0, 8))

        self._register(
            ttk.Button(row_actions, text="仅下载并校验固件", style="Action.TButton", command=self._on_download_only)
        ).pack(side="left", padx=(0, 8))
        self._register(
            ttk.Button(row_actions, text="从本地目录直接刷机", style="Action.TButton", command=self._on_flash_local)
        ).pack(side="left")

    def _build_adb_tab(self, parent: ttk.Frame) -> None:
        # 卡片 A：Shizuku 免 Root 激活
        card_sz = self._make_card(parent, "1. Shizuku 免 Root 系统级权限激活（不解 BL / 不熔断 Knox）")
        tk.Label(
            card_sz,
            text=(
                "适用于美版 U/U1 等锁 BL 三星机型：无需 Root，激活 Shizuku 后可配合 Scene、冰箱、雹(Hail)、黑阈、App Ops 等"
                "实现软件冻结、精简预装、高级系统管理。"
            ),
            bg=COLOR_CARD,
            fg=COLOR_MUTED,
            font=("Microsoft YaHei UI", 8),
            anchor="w",
            justify="left",
        ).pack(fill="x", pady=(4, 6))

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
        self.lbl_shizuku.pack(fill="x", pady=(4, 0))

        # 卡片 B：常用三星免 Root ADB 工具箱
        card_tools = self._make_card(parent, "2. 常用三星免 Root ADB 快捷工具")

        row_quick = ttk.Frame(card_tools, style="Card.TFrame")
        row_quick.pack(fill="x", pady=(6, 6))
        self._register(ttk.Button(row_quick, text="查看 CSC / 运营商详情", command=self._on_inspect_csc)).pack(side="left", padx=(0, 6))
        self._register(ttk.Button(row_quick, text="导出设备信息快照 (.txt)", command=self._on_export_device_snapshot)).pack(side="left", padx=(0, 6))
        self._register(ttk.Button(row_quick, text="一键安装本地 APK", command=self._on_install_apk)).pack(side="left", padx=(0, 6))
        self._register(ttk.Button(row_quick, text="动画提速 (0.5x)", command=lambda: self._on_set_anim_scale("0.5"))).pack(side="left", padx=(0, 6))
        self._register(ttk.Button(row_quick, text="恢复默认动画 (1.0x)", command=lambda: self._on_set_anim_scale("1.0"))).pack(side="left")

        row_reboot = ttk.Frame(card_tools, style="Card.TFrame")
        row_reboot.pack(fill="x", pady=(0, 6))
        ttk.Label(row_reboot, text="快捷重启：", style="Card.TLabel").pack(side="left")
        self._register(ttk.Button(row_reboot, text="普通重启", command=lambda: self._on_adb_reboot(""))).pack(side="left", padx=(4, 6))
        self._register(ttk.Button(row_reboot, text="重启到 Recovery", command=lambda: self._on_adb_reboot("recovery"))).pack(side="left", padx=(0, 6))
        self._register(ttk.Button(row_reboot, text="重启到挖煤 (Download)", command=lambda: self._on_adb_reboot("download"))).pack(side="left")

        # 软件包安全停用/恢复（免 Root 精简预装）
        row_pkg = ttk.Frame(card_tools, style="Card.TFrame")
        row_pkg.pack(fill="x", pady=(2, 4))
        ttk.Label(row_pkg, text="应用包名：", style="Card.TLabel").pack(side="left")
        self._register(ttk.Entry(row_pkg, textvariable=self.var_pkg_name, width=32, font=("Consolas", 9))).pack(side="left", padx=(4, 6))
        self._register(ttk.Button(row_pkg, text="停用(冻结)", command=self._on_disable_pkg)).pack(side="left", padx=(0, 4))
        self._register(ttk.Button(row_pkg, text="恢复(启用)", command=self._on_enable_pkg)).pack(side="left", padx=(0, 6))
        self._register(ttk.Button(row_pkg, text="列出已停用包", command=lambda: self._on_list_pkgs("-d"))).pack(side="left", padx=(0, 4))
        self._register(ttk.Button(row_pkg, text="列出第三方包", command=lambda: self._on_list_pkgs("-3"))).pack(side="left")

        # 自定义 ADB Shell
        row_shell = ttk.Frame(card_tools, style="Card.TFrame")
        row_shell.pack(fill="x", pady=(4, 0))
        ttk.Label(row_shell, text="adb shell：", style="Card.TLabel").pack(side="left")
        self._register(ttk.Entry(row_shell, textvariable=self.var_custom_adb, font=("Consolas", 9))).pack(side="left", fill="x", expand=True, padx=(4, 6))
        self._register(ttk.Button(row_shell, text="执行命令", command=self._on_run_custom_shell)).pack(side="left")

    def _make_card(self, parent: tk.Widget, title: str, expand: bool = False) -> tk.Frame:
        outer = tk.Frame(parent, bg=COLOR_CARD, highlightbackground=COLOR_BORDER, highlightthickness=1)
        outer.pack(fill="both" if expand else "x", expand=expand, pady=(0, 7))
        inner = tk.Frame(outer, bg=COLOR_CARD, padx=11, pady=8)
        inner.pack(fill="both", expand=True)
        ttk.Label(inner, text=title, style="CardTitle.TLabel").pack(anchor="w")
        return inner

    def _bind_events(self) -> None:
        self.var_model_input.trace_add("write", lambda *_: self._update_model_preview())
        self.var_csc.trace_add("write", lambda *_: self._update_model_preview())
        self.combo_version.bind("<<ComboboxSelected>>", self._on_version_selected)

    def _check_kernels_on_start(self) -> None:
        if not self.samloader_exe:
            self._append_log("【错误】未找到内置 samloader.exe，刷机与下载功能不可用。")
            self.var_status.set("缺少内核：未找到 samloader.exe")
        else:
            self._append_log(f"刷机内核已就绪：{self.samloader_exe}")

        if not self.adb_exe:
            self._append_log("【提示】未找到内置 adb.exe，ADB 读机与 Shizuku 激活功能不可用。")
        else:
            self._append_log(f"ADB 内核已就绪：{self.adb_exe}")

        self._append_log("提示：点击「一键全面检测」可自动检查三星 USB 驱动、读取开机手机真实型号与 BL 位，或识别挖煤设备。")

    def _update_model_preview(self) -> None:
        res = normalize_model(self.var_model_input.get(), force_u1=self.var_auto_u1.get())
        csc = self.var_csc.get().strip().upper() or "XAA"
        if res.valid:
            self.lbl_model_preview.configure(text=f"{res.message}   |   区域 CSC：{csc}", fg=COLOR_SUCCESS)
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
                text=(
                    f"目标固件 PDA：{ver.pda}  |  目标 BL 位：{ver.bl_display}  "
                    "（可插线点「ADB 读机」自动比对，或人工确认手机当前版本号倒数第 5 位 ≤ 此值）"
                ),
                bg=COLOR_WARN_BG,
                fg=COLOR_WARN_FG,
            )
        elif dev and dev.bl_bit:
            self.lbl_bl_tip.configure(
                text=f"已读取手机当前 BL 位：{dev.bl_display}（点击「查询 U1 版本」将自动比对是否允许刷入）",
                bg=COLOR_SUCCESS_BG,
                fg=COLOR_SUCCESS,
            )

    def _on_version_selected(self, _event: object = None) -> None:
        self._refresh_bl_banner()

    def _get_validated_target(self) -> Optional[tuple[str, str]]:
        res = normalize_model(self.var_model_input.get(), force_u1=self.var_auto_u1.get())
        if not res.valid:
            messagebox.showwarning("型号无效", res.message)
            return None
        csc = self.var_csc.get().strip().upper()
        if len(csc) != 3 or not csc.isalnum():
            messagebox.showwarning("区域代码无效", "请输入 3 位三星 CSC 区域代码，例如美版公开无锁为 XAA。")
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

    def _on_open_dir(self) -> None:
        path = Path(self.var_save_root.get().strip() or str(app_base_dir() / "firmware"))
        path.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            os.startfile(str(path))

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

    def _on_stop_task(self) -> None:
        if self.flashing_now:
            ok = messagebox.askyesno(
                "高危操作警告",
                "当前正在向手机写入固件！强行中断可能导致手机系统损坏无法开机（需重新进挖煤刷机恢复）。\n\n确定强行终止吗？",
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

    # ========================= 连接检测与 ADB 自动读机 =========================

    def _on_full_connection_check(self) -> None:
        backend = self.var_usb_backend.get()

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set("正在检测 Windows 三星驱动、开机 ADB 与挖煤模式连接..."))
                self._post_ui(lambda: self._append_log("=== 开始全面连接检测 ==="))

                # 1. Windows 驱动 / 端口检测
                drv = inspect_windows_samsung_drivers()
                self._post_ui(lambda s=drv.summary_text(): self.var_driver_summary.set(f"驱动 / 端口：{s}"))
                self._post_ui(lambda s=drv.summary_text(): self._append_log(f"[驱动检测] {s}"))
                for item in drv.modem_ports + drv.adb_interfaces + drv.problem_devices:
                    self._post_ui(lambda i=item: self._append_log(f"  - {i}"))

                badge_text = "未检测到设备"
                badge_ok = False

                # 2. 开机 ADB 检测
                if self.adb:
                    info, msg = self.adb.read_device_info()
                    if info and info.state == "device":
                        self._apply_adb_device_info(info)
                        badge_text = f"ADB 已连：{info.model or info.serial} (BL:{info.bl_bit or '?'})"
                        badge_ok = True
                        self._post_ui(lambda m=msg: self._append_log(f"[ADB 读机] {m}"))
                    elif info and info.state == "unauthorized":
                        self._post_ui(lambda m=msg: self.var_adb_summary.set(f"开机 ADB：{m}"))
                        self._post_ui(lambda m=msg: self._append_log(f"[ADB 读机] {m}"))
                        badge_text = "ADB 待手机授权"
                    else:
                        self._post_ui(lambda m=msg: self.var_adb_summary.set(f"开机 ADB：{m}"))
                        self._post_ui(lambda m=msg: self._append_log(f"[ADB 读机] {m}"))

                # 3. 挖煤模式检测
                if self.runner:
                    code, out = self._run_samloader(["--usb-backend", backend, "detect", "--json"])
                    if code == 0:
                        parsed = parse_detect_json(out)
                        detail = ""
                        if parsed:
                            detail = " / ".join(
                                str(x) for x in (parsed.get("model") or parsed.get("product"), parsed.get("port") or parsed.get("path")) if x
                            )
                        badge_text = f"挖煤已连：{detail}" if detail else "挖煤模式已连接"
                        badge_ok = True
                        self._post_ui(lambda t=badge_text: self._append_log(f"[挖煤检测] {t}"))

                self._post_ui(lambda t=badge_text, ok=badge_ok: self._set_device_badge(t, ok))
                self._post_ui(lambda t=badge_text: self.var_status.set(f"全面检测完成：{t}"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _apply_adb_device_info(self, info: AdbDeviceInfo) -> None:
        def update() -> None:
            self.connected_adb_info = info
            self.var_adb_summary.set(f"开机 ADB：{info.summary_line()}")
            if info.model:
                self.var_model_input.set(info.model)
            self._set_device_badge(f"ADB 已连：{info.model or info.serial} (BL:{info.bl_bit or '?'})", True)
            self._refresh_bl_banner()

        self._post_ui(update)

    def _on_adb_read_device(self) -> None:
        if not self.adb:
            messagebox.showerror("缺少 ADB", "未找到内置 adb.exe，无法读取开机设备。")
            return

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set("正在通过 ADB 读取开机手机型号、CSC 与 BL 位..."))
                info, msg = self.adb.read_device_info()
                self._post_ui(lambda m=msg: self._append_log(f"[ADB 读机] {m}"))
                if info and info.state == "device":
                    self._apply_adb_device_info(info)
                    self._post_ui(
                        lambda i=info: self.var_status.set(
                            f"已读取手机 {i.model}（当前 BL 位：{i.bl_display}），已自动填入型号输入框"
                        )
                    )
                else:
                    self._post_ui(lambda m=msg: self.var_adb_summary.set(f"开机 ADB：{m}"))
                    self._post_ui(lambda m=msg: self.var_status.set(m))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_adb_reboot_download(self) -> None:
        self._on_adb_reboot("download")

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
                    summary = "已连接挖煤设备"
                    if info:
                        detail = " / ".join(
                            str(x) for x in (info.get("model") or info.get("product"), info.get("port") or info.get("path")) if x
                        )
                        if detail:
                            summary = f"挖煤已连：{detail}"
                    self._post_ui(lambda s=summary: self._set_device_badge(s, True))
                    self._post_ui(lambda s=summary: self.var_status.set(f"设备检测成功：{s}"))
                else:
                    self._post_ui(lambda: self._set_device_badge("未检测到挖煤设备", False))
                    self._post_ui(lambda: self.var_status.set("未检测到挖煤模式设备：请确认已进 Download Mode 并装好三星驱动"))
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
                self._post_ui(lambda: self.var_status.set("正在通过 Modem 通道发送进入挖煤模式指令..."))
                code, _ = self._run_samloader(["--usb-backend", backend, "reboot-download"])
                if code == 0:
                    self._post_ui(lambda: self.var_status.set("指令已发送，等待手机进入蓝绿挖煤界面"))
                else:
                    self._post_ui(lambda: self.var_status.set("发送失败：如手机已开 USB 调试请改点「ADB 重启进挖煤」，或手动按键进挖煤"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    # ========================= U1 固件查询 / 下载 / 刷机 =========================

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
                self._post_ui(lambda: self.var_status.set(f"正在查询 {model} ({csc}) 官方 U1 固件..."))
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
                    self._post_ui(lambda: self.var_status.set("未解析到可用固件版本，请查看日志详情"))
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

    def _on_download_only(self) -> None:
        self._start_download_pipeline(flash_after=False)

    def _on_one_click_flash(self) -> None:
        self._start_download_pipeline(flash_after=True)

    def _start_download_pipeline(self, flash_after: bool) -> None:
        if not self.runner:
            return
        target = self._get_validated_target()
        if not target:
            return
        model, csc = target
        use_home_csc = self.var_csc_mode.get() == "home_csc"
        verify_md5 = self.var_verify_md5.get()
        auto_reboot = self.var_auto_reboot.get()
        force_redownload = self.var_force_redownload.get()
        backend = self.var_usb_backend.get()
        threads = self.var_threads.get().strip() or "8"
        save_root = Path(self.var_save_root.get().strip() or str(app_base_dir() / "firmware"))
        selected_ver = self._get_selected_version_info()

        def worker() -> None:
            try:
                ver_info = selected_ver
                if ver_info is None or not ver_info.pda.startswith(model.replace("SM-", "")):
                    self._post_ui(lambda: self.var_status.set(f"步骤 1/4：查询 {model} ({csc}) 最新 U1 固件..."))
                    code, out = self._run_samloader(["check-update", "-m", model, "-r", csc])
                    if self._check_cancelled():
                        return
                    if code != 0:
                        self._post_ui(lambda: self.var_status.set("查询固件版本失败，已中止"))
                        return
                    parsed = parse_firmware_versions(out)
                    if not parsed:
                        self._post_ui(lambda: self.var_status.set("未查询到可用 U1 固件版本"))
                        return
                    ver_info = parsed[0]

                    def sync_ver(items: List[FirmwareVersionInfo]) -> None:
                        self.versions = items
                        self.combo_version["values"] = [v.display_label for v in items]
                        self.combo_version.current(0)
                        self._refresh_bl_banner()

                    self._post_ui(lambda p=parsed: sync_ver(p))

                assert ver_info is not None
                # 如果已经通过 ADB 读取过当前手机 BL 位，直接拦截降级风险
                dev = self.connected_adb_info
                if flash_after and dev and dev.bl_decimal is not None and ver_info.bl_decimal is not None:
                    can_flash, bl_msg = compare_bl_levels(dev.bl_bit, dev.bl_decimal, ver_info.bl_bit, ver_info.bl_decimal)
                    if can_flash is False:
                        self._post_ui(lambda m=bl_msg: self._append_log(f"[BL 防回滚拦截] {m}"))
                        self._post_ui(lambda m=bl_msg: self.var_status.set("已拦截：当前手机 BL 位高于目标 U1 固件，无法降级刷入"))
                        self._post_ui(lambda m=bl_msg: messagebox.showerror("BL 防回滚拦截", m))
                        return

                out_dir = save_root / f"{model}_{csc}_{ver_info.pda}"
                out_dir.mkdir(parents=True, exist_ok=True)

                fw_files = find_firmware_files(out_dir, use_home_csc)
                need_download = force_redownload or not fw_files.is_complete()

                if need_download:
                    select_keys = "bl,ap,cp,home_csc" if use_home_csc else "bl,ap,cp,csc"
                    self._post_ui(
                        lambda: self.var_status.set(
                            f"步骤 2/4：正在流式下载并解密 {model} ({ver_info.pda}) [{select_keys}]..."
                        )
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

                    code, _ = self._run_samloader(dl_args, track_progress=True)
                    if self._check_cancelled():
                        return
                    if code != 0:
                        self._post_ui(lambda: self.var_status.set("固件下载或解压失败，请查看日志（支持断点续传）"))
                        return
                    fw_files = find_firmware_files(out_dir, use_home_csc)
                else:
                    self._post_ui(lambda: self._append_log(f"检测到本地已有完整四件套，跳过下载直接复用：{out_dir}"))

                missing = fw_files.missing_names(use_home_csc)
                if missing:
                    self._post_ui(lambda m=missing: self.var_status.set(f"固件文件不完整，缺少：{', '.join(m)}"))
                    return

                if verify_md5:
                    self._post_ui(lambda: self.var_status.set("步骤 3/4：正在校验四件套 MD5 完整性..."))
                    self._post_ui(lambda: self.progress.configure(mode="indeterminate"))
                    self._post_ui(lambda: self.progress.start(12))
                    code, _ = self._run_samloader(["verify-md5", *[str(p) for p in fw_files.all_files()]])
                    if self._check_cancelled():
                        return
                    if code != 0:
                        self._post_ui(lambda: self.var_status.set("MD5 校验失败！固件包可能已损坏，请勾选「忽略缓存重下」后重试"))
                        return

                if not flash_after:
                    self._post_ui(lambda: self._set_progress(100))
                    self._post_ui(lambda d=out_dir: self.var_status.set(f"完成！U1 固件已下载并校验就绪：{d}"))
                    return

                confirmed = self._confirm_flash_from_worker(
                    model=model,
                    csc=csc,
                    ver_info=ver_info,
                    fw_files=fw_files,
                    use_home_csc=use_home_csc,
                    backend=backend,
                )
                if not confirmed:
                    self._post_ui(lambda: self.var_status.set("已取消刷机（固件已保留在本地目录，随时可用「从本地目录直接刷机」）"))
                    return

                self._execute_flash(fw_files=fw_files, backend=backend, auto_reboot=auto_reboot)
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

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
            messagebox.showerror(
                "未找到完整四件套",
                f"目录：{folder}\n\n缺少以下文件：{', '.join(missing)}",
            )
            return

        verify_md5 = self.var_verify_md5.get()
        auto_reboot = self.var_auto_reboot.get()
        backend = self.var_usb_backend.get()

        def worker() -> None:
            try:
                if verify_md5:
                    self._post_ui(lambda: self.var_status.set("正在校验本地四件套 MD5 完整性..."))
                    code, _ = self._run_samloader(["verify-md5", *[str(p) for p in fw_files.all_files()]])
                    if self._check_cancelled():
                        return
                    if code != 0:
                        self._post_ui(lambda: self.var_status.set("本地固件 MD5 校验失败，已中止刷机"))
                        return

                confirmed = self._confirm_flash_from_worker(
                    model=folder.name,
                    csc="本地包",
                    ver_info=None,
                    fw_files=fw_files,
                    use_home_csc=use_home_csc,
                    backend=backend,
                )
                if not confirmed:
                    self._post_ui(lambda: self.var_status.set("已取消本地刷机"))
                    return

                self._execute_flash(fw_files=fw_files, backend=backend, auto_reboot=auto_reboot)
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _confirm_flash_from_worker(
        self,
        model: str,
        csc: str,
        ver_info: Optional[FirmwareVersionInfo],
        fw_files: FirmwareFiles,
        use_home_csc: bool,
        backend: str,
    ) -> bool:
        done_evt = threading.Event()
        decision = {"ok": False}

        wipe_tip = (
            "数据模式：HOME_CSC（保留数据；注意：U 跨刷 U1 用此模式可能卡开机）"
            if use_home_csc
            else "数据模式：CSC（将清空手机全部数据！请确认已提前做好备份）"
        )
        ver_line = f"目标版本：{ver_info.pda}（BL位：{ver_info.bl_display}）\n" if ver_info else "目标版本：本地目录四件套\n"
        bl_check_line = ""
        if ver_info and self.connected_adb_info and self.connected_adb_info.bl_decimal is not None:
            _, bl_msg = compare_bl_levels(
                self.connected_adb_info.bl_bit,
                self.connected_adb_info.bl_decimal,
                ver_info.bl_bit,
                ver_info.bl_decimal,
            )
            bl_check_line = f"自动 BL 比对：{bl_msg}\n"

        assert fw_files.bl and fw_files.ap and fw_files.cp and fw_files.csc
        summary = (
            f"即将开始向手机刷入 U1 固件，请逐项核对：\n\n"
            f"目标型号：{model} ({csc})\n"
            f"{ver_line}"
            f"{bl_check_line}"
            f"{wipe_tip}\n"
            f"USB 后端：{backend}\n\n"
            f"将刷入文件：\n"
            f"  • BL : {fw_files.bl.name}\n"
            f"  • AP : {fw_files.ap.name}\n"
            f"  • CP : {fw_files.cp.name}\n"
            f"  • CSC: {fw_files.csc.name}\n\n"
            f"点击「是」后程序将等待已进入挖煤模式（Download Mode）的手机立即开刷，刷写期间切勿拔线！"
        )

        def ask() -> None:
            decision["ok"] = messagebox.askyesno("刷机前最终确认", summary, icon="warning")
            done_evt.set()

        self._post_ui(ask)
        done_evt.wait()
        return decision["ok"]

    def _execute_flash(self, fw_files: FirmwareFiles, backend: str, auto_reboot: bool) -> None:
        assert fw_files.bl and fw_files.ap and fw_files.cp and fw_files.csc
        self._post_ui(lambda: self.var_status.set("步骤 4/4：正在等待挖煤模式手机连接并刷入 U1 固件（切勿拔线）..."))
        self._post_ui(lambda: self._set_device_badge("等待挖煤设备连接...", False))

        flash_args = [
            "--usb-backend",
            backend,
            "flash",
            "--wait",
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
        code, _ = self._run_samloader(flash_args, track_progress=True)
        self.flashing_now = False

        if self._check_cancelled():
            return

        if code == 0:
            self._post_ui(lambda: self._set_progress(100))
            self._post_ui(lambda: self._set_device_badge("刷机已完成", True))
            self._post_ui(lambda: self.var_status.set("刷机成功！手机正在重启，首次开机耗时 3–5 分钟请耐心等待。"))
            self._post_ui(lambda: messagebox.showinfo("刷机完成", "U1 固件刷入成功！手机首次开机较慢请耐心等待。"))
        else:
            self._post_ui(lambda: self.var_status.set("刷机失败，请查看日志（常见原因：BL 版本高于目标包、驱动异常或数据线松动）"))
            self._post_ui(
                lambda: messagebox.showerror(
                    "刷机失败",
                    "刷入过程中返回错误，请查看底部日志。\n\n"
                    "常见排查：\n"
                    "1. 检查手机屏幕红字是否提示 SW REV CHECK FAIL（BL 不可降级）；\n"
                    "2. 尝试切换 USB 后端（vcom / nusb）或更换主板后置 USB 口；\n"
                    "3. 已下载的四件套保存在固件目录，也可直接拖入 Patched Odin 刷入。",
                )
            )

    # ========================= 免 Root 工具箱 (Shizuku / ADB) =========================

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
        self._apply_adb_device_info(info)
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
                    self._post_ui(lambda m=msg: messagebox.showinfo("Shizuku 激活成功", f"{m}\n\n现在可以拔掉数据线正常使用了（重启手机前持续有效）。"))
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
                if code == 0:
                    self._post_ui(lambda: self.var_status.set("已开启无线 ADB (端口 5555)，同局域网下可用 adb connect <手机IP>:5555 连接"))
                else:
                    self._post_ui(lambda: self.var_status.set("开启无线 ADB 失败，请查看日志"))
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
                out_path = app_base_dir() / f"device_snapshot_{model_tag}_{ts}.txt"
                out_path.write_text(out, encoding="utf-8")
                self._post_ui(lambda p=out_path: self._append_log(f"设备完整属性快照已保存：{p}"))
                self._post_ui(lambda p=out_path: self.var_status.set(f"快照已导出：{p}"))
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
                if code == 0:
                    self._post_ui(lambda: self.var_status.set(f"APK 安装成功：{Path(apk).name}"))
                else:
                    self._post_ui(lambda: self.var_status.set("APK 安装失败，请查看日志"))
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
                self._post_ui(
                    lambda: self.var_status.set(f"动画倍率已设置为 {scale}x（即时生效）" if ok_all else "部分动画参数设置失败")
                )
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_adb_reboot(self, mode: str) -> None:
        label = {"": "普通重启", "recovery": "重启到 Recovery", "download": "重启到挖煤模式 (Download Mode)"}.get(mode, mode)
        if not messagebox.askyesno("确认重启", f"确定通过 ADB 将已连接手机执行「{label}」吗？"):
            return

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set(f"正在执行 ADB {label}..."))
                serial = self._require_adb_online_serial()
                if not serial:
                    return
                args = ["-s", serial, "reboot"] + ([mode] if mode else [])
                code, _ = self._run_adb(args, timeout=20)
                if code == 0:
                    self._post_ui(lambda: self.var_status.set(f"已发送「{label}」指令，请留意手机屏幕变化"))
                else:
                    self._post_ui(lambda: self.var_status.set(f"ADB {label} 失败，请查看日志"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_disable_pkg(self) -> None:
        pkg = self.var_pkg_name.get().strip()
        if not pkg or " " in pkg:
            messagebox.showwarning("包名无效", "请输入合法的 Android 应用包名，例如 com.example.app")
            return
        if not messagebox.askyesno("停用确认", f"将对当前用户安全停用（冻结）以下应用：\n{pkg}\n\n（不会删除系统分区，随时可点「恢复」找回）"):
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
        if self.busy:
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
