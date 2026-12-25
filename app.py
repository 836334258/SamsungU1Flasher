# -*- coding: utf-8 -*-
"""三星美版 U1 一键刷机工具（Windows GUI）。"""

from __future__ import annotations

import ctypes
import os
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable, List, Optional

from core import (
    COMMON_U1_CSCS,
    FirmwareFiles,
    FirmwareVersionInfo,
    SamloaderRunner,
    app_base_dir,
    find_firmware_files,
    locate_samloader_exe,
    normalize_model,
    parse_detect_json,
    parse_firmware_versions,
)


APP_TITLE = "三星美版 U1 一键刷机工具 (SamsungU1Flasher)"
APP_VERSION = "v1.0.0"

COLOR_BG = "#F3F6FA"
COLOR_CARD = "#FFFFFF"
COLOR_BORDER = "#DCE3EE"
COLOR_PRIMARY = "#1428A0"
COLOR_PRIMARY_HOVER = "#1E3AC8"
COLOR_SUCCESS = "#0F766E"
COLOR_WARN_BG = "#FFF7ED"
COLOR_WARN_FG = "#9A3412"
COLOR_DANGER = "#B91C1C"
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
        self.root.geometry("920x740")
        self.root.minsize(840, 660)
        self.root.configure(bg=COLOR_BG)

        self.ui_queue: queue.Queue[Callable[[], None]] = queue.Queue()
        self.samloader_exe = locate_samloader_exe()
        self.runner = SamloaderRunner(self.samloader_exe) if self.samloader_exe else None

        self.busy = False
        self.flashing_now = False
        self.versions: List[FirmwareVersionInfo] = []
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
        self.var_status = tk.StringVar(value="就绪：请输入型号并点击「查询 U1 版本」或「一键下载并刷入 U1」")
        self.var_device_status = tk.StringVar(value="设备状态：未检测")

        self._setup_styles()
        self._build_ui()
        self._bind_events()
        self._update_model_preview()
        self._check_kernel_on_start()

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
        style.configure("Card.TFrame", background=COLOR_CARD)
        style.configure("Card.TLabel", background=COLOR_CARD, foreground=COLOR_TEXT)
        style.configure("CardMuted.TLabel", background=COLOR_CARD, foreground=COLOR_MUTED)
        style.configure("CardTitle.TLabel", background=COLOR_CARD, foreground=COLOR_PRIMARY, font=("Microsoft YaHei UI", 10, "bold"))
        style.configure("Card.TCheckbutton", background=COLOR_CARD, foreground=COLOR_TEXT)
        style.configure("Card.TRadiobutton", background=COLOR_CARD, foreground=COLOR_TEXT)
        style.configure("Action.TButton", font=bold_font, padding=(12, 6))
        style.configure("TProgressbar", thickness=14)

    def _build_ui(self) -> None:
        # 顶部标题栏
        header = tk.Frame(self.root, bg=COLOR_PRIMARY, height=58)
        header.pack(fill="x")
        header.pack_propagate(False)

        tk.Label(
            header,
            text="三星美版 U1 一键刷机工具",
            bg=COLOR_PRIMARY,
            fg="#FFFFFF",
            font=("Microsoft YaHei UI", 13, "bold"),
        ).pack(side="left", padx=18, pady=(10, 0), anchor="n")

        tk.Label(
            header,
            text="基于 samloader-rs 官方内核  |  自动映射 U → U1  |  流式解密与校验",
            bg=COLOR_PRIMARY,
            fg="#CBD5E1",
            font=("Microsoft YaHei UI", 9),
        ).pack(side="left", padx=(6, 0), pady=(16, 0), anchor="n")

        self.lbl_device_badge = tk.Label(
            header,
            textvariable=self.var_device_status,
            bg="#1E3A8A",
            fg="#E2E8F0",
            font=("Microsoft YaHei UI", 9),
            padx=10,
            pady=4,
        )
        self.lbl_device_badge.pack(side="right", padx=16, pady=14)

        main = tk.Frame(self.root, bg=COLOR_BG)
        main.pack(fill="both", expand=True, padx=14, pady=12)

        # 卡片 1：型号与版本查询
        card1 = self._make_card(main, "1. 型号与 U1 目标固件")
        row1 = ttk.Frame(card1, style="Card.TFrame")
        row1.pack(fill="x", pady=(6, 4))

        ttk.Label(row1, text="输入型号：", style="Card.TLabel").pack(side="left")
        self.entry_model = ttk.Entry(row1, textvariable=self.var_model_input, width=18, font=("Consolas", 10, "bold"))
        self.entry_model.pack(side="left", padx=(4, 12))

        ttk.Label(row1, text="区域 CSC：", style="Card.TLabel").pack(side="left")
        self.combo_csc = ttk.Combobox(row1, textvariable=self.var_csc, values=COMMON_U1_CSCS, width=8, font=("Consolas", 10))
        self.combo_csc.pack(side="left", padx=(4, 12))

        ttk.Checkbutton(
            row1,
            text="自动转为美版无锁 U1 型号",
            variable=self.var_auto_u1,
            style="Card.TCheckbutton",
            command=self._update_model_preview,
        ).pack(side="left", padx=(0, 12))

        ttk.Checkbutton(
            row1,
            text="列出历史版本",
            variable=self.var_list_all,
            style="Card.TCheckbutton",
        ).pack(side="left")

        self.lbl_model_preview = tk.Label(
            card1,
            text="",
            bg=COLOR_CARD,
            fg=COLOR_SUCCESS,
            font=("Microsoft YaHei UI", 9, "bold"),
            anchor="w",
            justify="left",
        )
        self.lbl_model_preview.pack(fill="x", pady=(2, 2))

        self.lbl_model_warning = tk.Label(
            card1,
            text="",
            bg=COLOR_WARN_BG,
            fg=COLOR_WARN_FG,
            font=("Microsoft YaHei UI", 9),
            anchor="w",
            justify="left",
            padx=8,
            pady=4,
        )

        row_ver = ttk.Frame(card1, style="Card.TFrame")
        row_ver.pack(fill="x", pady=(6, 2))
        ttk.Label(row_ver, text="目标版本：", style="Card.TLabel").pack(side="left")
        self.combo_version = ttk.Combobox(
            row_ver,
            textvariable=self.var_selected_version,
            state="readonly",
            font=("Consolas", 9),
        )
        self.combo_version.pack(side="left", fill="x", expand=True, padx=(4, 8))
        self.btn_query = ttk.Button(row_ver, text="查询 U1 版本", command=self._on_check_update)
        self.btn_query.pack(side="left")

        self.lbl_bl_tip = tk.Label(
            card1,
            text="提示：查询后会自动标出 BL 二进制位（PDA 倒数第 5 位）。手机当前系统 BL 位必须 ≤ 目标固件 BL 位才能刷入。",
            bg=COLOR_WARN_BG,
            fg=COLOR_WARN_FG,
            font=("Microsoft YaHei UI", 8),
            anchor="w",
            padx=8,
            pady=4,
        )
        self.lbl_bl_tip.pack(fill="x", pady=(6, 0))

        # 卡片 2：刷机与下载设置
        card2 = self._make_card(main, "2. 下载与刷机参数")

        row_csc_mode = ttk.Frame(card2, style="Card.TFrame")
        row_csc_mode.pack(fill="x", pady=(6, 4))
        ttk.Label(row_csc_mode, text="数据分区：", style="Card.TLabel").pack(side="left")
        ttk.Radiobutton(
            row_csc_mode,
            text="CSC（清空全部数据，U 跨刷 U1 强烈推荐）",
            value="csc",
            variable=self.var_csc_mode,
            style="Card.TRadiobutton",
        ).pack(side="left", padx=(6, 16))
        ttk.Radiobutton(
            row_csc_mode,
            text="HOME_CSC（保留数据，仅适合已是 U1 升级）",
            value="home_csc",
            variable=self.var_csc_mode,
            style="Card.TRadiobutton",
        ).pack(side="left")

        row_opts = ttk.Frame(card2, style="Card.TFrame")
        row_opts.pack(fill="x", pady=(4, 4))

        ttk.Checkbutton(row_opts, text="刷前 MD5 校验", variable=self.var_verify_md5, style="Card.TCheckbutton").pack(side="left", padx=(0, 14))
        ttk.Checkbutton(row_opts, text="刷完自动重启", variable=self.var_auto_reboot, style="Card.TCheckbutton").pack(side="left", padx=(0, 14))
        ttk.Checkbutton(row_opts, text="忽略本地缓存强制重下", variable=self.var_force_redownload, style="Card.TCheckbutton").pack(side="left", padx=(0, 18))

        ttk.Label(row_opts, text="USB 后端：", style="Card.TLabel").pack(side="left")
        ttk.Combobox(
            row_opts,
            textvariable=self.var_usb_backend,
            values=["vcom", "nusb"],
            state="readonly",
            width=7,
        ).pack(side="left", padx=(4, 12))

        ttk.Label(row_opts, text="下载线程：", style="Card.TLabel").pack(side="left")
        ttk.Combobox(
            row_opts,
            textvariable=self.var_threads,
            values=["4", "8", "12", "16"],
            state="readonly",
            width=4,
        ).pack(side="left", padx=(4, 0))

        row_dir = ttk.Frame(card2, style="Card.TFrame")
        row_dir.pack(fill="x", pady=(4, 0))
        ttk.Label(row_dir, text="固件保存：", style="Card.TLabel").pack(side="left")
        ttk.Entry(row_dir, textvariable=self.var_save_root, font=("Consolas", 9)).pack(side="left", fill="x", expand=True, padx=(4, 6))
        ttk.Button(row_dir, text="浏览...", command=self._on_browse_dir).pack(side="left", padx=(0, 4))
        ttk.Button(row_dir, text="打开目录", command=self._on_open_dir).pack(side="left")

        # 操作按钮区
        action_bar = tk.Frame(main, bg=COLOR_BG)
        action_bar.pack(fill="x", pady=(10, 8))

        self.btn_one_click = tk.Button(
            action_bar,
            text="一键下载并刷入 U1",
            bg=COLOR_PRIMARY,
            fg="#FFFFFF",
            activebackground=COLOR_PRIMARY_HOVER,
            activeforeground="#FFFFFF",
            relief="flat",
            cursor="hand2",
            font=("Microsoft YaHei UI", 10, "bold"),
            padx=18,
            pady=7,
            command=self._on_one_click_flash,
        )
        self.btn_one_click.pack(side="left", padx=(0, 8))

        self.btn_download_only = ttk.Button(action_bar, text="仅下载并校验固件", style="Action.TButton", command=self._on_download_only)
        self.btn_download_only.pack(side="left", padx=(0, 8))

        self.btn_flash_local = ttk.Button(action_bar, text="从本地目录直接刷机", style="Action.TButton", command=self._on_flash_local)
        self.btn_flash_local.pack(side="left", padx=(0, 8))

        self.btn_detect = ttk.Button(action_bar, text="检测挖煤设备", command=self._on_detect_device)
        self.btn_detect.pack(side="left", padx=(0, 6))

        self.btn_reboot_dl = ttk.Button(action_bar, text="开机进挖煤", command=self._on_reboot_download)
        self.btn_reboot_dl.pack(side="left", padx=(0, 6))

        self.btn_stop = tk.Button(
            action_bar,
            text="停止任务",
            bg="#E2E8F0",
            fg=COLOR_DANGER,
            relief="flat",
            font=("Microsoft YaHei UI", 9, "bold"),
            padx=12,
            pady=6,
            state="disabled",
            command=self._on_stop_task,
        )
        self.btn_stop.pack(side="right")

        # 进度条与状态栏
        status_frame = tk.Frame(main, bg=COLOR_BG)
        status_frame.pack(fill="x", pady=(0, 6))

        tk.Label(
            status_frame,
            textvariable=self.var_status,
            bg=COLOR_BG,
            fg=COLOR_TEXT,
            font=("Microsoft YaHei UI", 9, "bold"),
            anchor="w",
        ).pack(fill="x", pady=(0, 4))

        self.progress = ttk.Progressbar(status_frame, mode="determinate", maximum=100)
        self.progress.pack(fill="x")

        # 实时日志区
        log_card = self._make_card(main, "3. 运行日志", expand=True)
        log_tools = ttk.Frame(log_card, style="Card.TFrame")
        log_tools.pack(fill="x", pady=(2, 4))
        ttk.Label(
            log_tools,
            text="下载进度、校验结果、挖煤设备识别及刷写详情都会实时显示在下方：",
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
        )
        scroll = ttk.Scrollbar(log_wrap, orient="vertical", command=self.txt_log.yview)
        self.txt_log.configure(yscrollcommand=scroll.set)
        self.txt_log.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    def _make_card(self, parent: tk.Widget, title: str, expand: bool = False) -> tk.Frame:
        outer = tk.Frame(parent, bg=COLOR_CARD, highlightbackground=COLOR_BORDER, highlightthickness=1)
        outer.pack(fill="both" if expand else "x", expand=expand, pady=(0, 8))
        inner = tk.Frame(outer, bg=COLOR_CARD, padx=12, pady=10)
        inner.pack(fill="both", expand=True)
        ttk.Label(inner, text=title, style="CardTitle.TLabel").pack(anchor="w")
        return inner

    def _bind_events(self) -> None:
        self.var_model_input.trace_add("write", lambda *_: self._update_model_preview())
        self.var_csc.trace_add("write", lambda *_: self._update_model_preview())
        self.combo_version.bind("<<ComboboxSelected>>", self._on_version_selected)

    def _check_kernel_on_start(self) -> None:
        if not self.samloader_exe:
            self._append_log("【错误】未找到内置 samloader.exe，请将官方 samloader.exe 放到程序同级 bin 目录。")
            self.var_status.set("缺少内核：未找到 samloader.exe")
            self._set_controls_enabled(False)
            return
        self._append_log(f"内核已就绪：{self.samloader_exe}")
        self._append_log("使用提示：U 跨刷 U1 建议先备份数据并保持勾选「CSC（清空数据）」，刷机前需安装三星 USB 驱动。")

    def _update_model_preview(self) -> None:
        res = normalize_model(self.var_model_input.get(), force_u1=self.var_auto_u1.get())
        csc = self.var_csc.get().strip().upper() or "XAA"
        if res.valid:
            self.lbl_model_preview.configure(
                text=f"{res.message}   |   区域 CSC：{csc}",
                fg=COLOR_SUCCESS,
            )
        else:
            self.lbl_model_preview.configure(text=res.message, fg=COLOR_DANGER)

        if res.warning:
            self.lbl_model_warning.configure(text=res.warning)
            if not self.lbl_model_warning.winfo_ismapped():
                self.lbl_model_warning.pack(fill="x", pady=(2, 2))
        else:
            if self.lbl_model_warning.winfo_ismapped():
                self.lbl_model_warning.pack_forget()

    def _on_version_selected(self, _event: object = None) -> None:
        info = self._get_selected_version_info()
        if info:
            self.lbl_bl_tip.configure(
                text=(
                    f"已选固件 PDA：{info.pda}  |  目标 BL 位：{info.bl_display}  "
                    "（请核对手机「设置 → 关于手机 → 软件信息 → 内部版本号」倒数第 5 位必须 ≤ 此值）"
                )
            )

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
        self._set_controls_enabled(not busy)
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

    def _set_controls_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for widget in (
            self.entry_model,
            self.combo_csc,
            self.btn_query,
            self.btn_one_click,
            self.btn_download_only,
            self.btn_flash_local,
            self.btn_detect,
            self.btn_reboot_dl,
        ):
            widget.configure(state=state)
        self.combo_version.configure(state="readonly" if enabled else "disabled")

    def _set_progress(self, pct: Optional[float]) -> None:
        if pct is None:
            return
        if str(self.progress.cget("mode")) != "determinate":
            self.progress.stop()
            self.progress.configure(mode="determinate")
        self.progress.configure(value=pct)

    def _start_worker(self, target: Callable[[], None]) -> None:
        if self.busy or not self.runner:
            return
        self.runner.reset_cancel()
        self._set_busy(True, indeterminate=True)
        threading.Thread(target=target, daemon=True).start()

    def _run_cmd(self, args: List[str], track_progress: bool = False) -> tuple[int, str]:
        assert self.runner is not None
        self._post_ui(lambda: self._append_log(f"> samloader {' '.join(args)}"))
        return self.runner.run(
            args,
            on_line=lambda line, is_cr: self._post_ui(lambda l=line, cr=is_cr: self._append_log(l, replace_last=cr)),
            on_progress=(lambda pct: self._post_ui(lambda p=pct: self._set_progress(p))) if track_progress else None,
        )

    def _on_stop_task(self) -> None:
        if not self.runner:
            return
        if self.flashing_now:
            ok = messagebox.askyesno(
                "高危操作警告",
                "当前正在向手机写入固件！强行中断可能导致手机系统损坏无法开机（需要重新挖煤刷机恢复）。\n\n确定要强行终止吗？",
            )
            if not ok:
                return
        if self.runner.cancel():
            self._append_log("已请求终止当前任务...")
            self.var_status.set("正在停止任务...")

    def _on_check_update(self) -> None:
        target = self._get_validated_target()
        if not target:
            return
        model, csc = target
        list_all = self.var_list_all.get()

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set(f"正在查询 {model} ({csc}) 官方最新 U1 固件..."))
                args = ["check-update", "-m", model, "-r", csc]
                if list_all:
                    args.append("-a")
                code, out = self._run_cmd(args)
                if self.runner and self.runner.is_cancelled:
                    self._post_ui(lambda: self.var_status.set("已取消查询"))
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
                    self._on_version_selected()
                    latest = parsed[0]
                    self.var_status.set(f"查询成功：共 {len(parsed)} 个版本，最新 PDA={latest.pda}（BL位: {latest.bl_display}）")

                self._post_ui(apply_versions)
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_detect_device(self) -> None:
        backend = self.var_usb_backend.get()

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set(f"正在检测挖煤模式设备（USB 后端: {backend}）..."))
                code, out = self._run_cmd(["--usb-backend", backend, "detect", "--json"])
                if code == 0:
                    info = parse_detect_json(out)
                    summary = "已连接挖煤设备"
                    if info:
                        model = info.get("model") or info.get("product") or ""
                        port = info.get("port") or info.get("path") or ""
                        detail = " / ".join(x for x in (str(model), str(port)) if x)
                        if detail:
                            summary = f"已连接：{detail}"
                    self._post_ui(lambda s=summary: self._set_device_badge(s, True))
                    self._post_ui(lambda s=summary: self.var_status.set(f"设备检测成功：{s}"))
                else:
                    self._post_ui(lambda: self._set_device_badge("未检测到挖煤设备", False))
                    self._post_ui(lambda: self.var_status.set("未检测到挖煤模式设备：请确认已装三星驱动并进入 Download Mode"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_reboot_download(self) -> None:
        if not messagebox.askyesno(
            "重启至挖煤模式",
            "将向已连接的开机状态三星手机发送进入 Download Mode（挖煤模式）的指令。\n请确保手机已开机并通过数据线直连电脑。\n\n是否继续？",
        ):
            return
        backend = self.var_usb_backend.get()

        def worker() -> None:
            try:
                self._post_ui(lambda: self.var_status.set("正在发送重启到挖煤模式指令..."))
                code, _ = self._run_cmd(["--usb-backend", backend, "reboot-download"])
                if code == 0:
                    self._post_ui(lambda: self.var_status.set("指令发送成功，请等待手机进入蓝绿挖煤界面后点击「检测挖煤设备」"))
                else:
                    self._post_ui(lambda: self.var_status.set("发送失败：可手动关机后按住「音量上+音量下」同时插线进入挖煤模式"))
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _set_device_badge(self, text: str, connected: bool) -> None:
        self.var_device_status.set(f"设备状态：{text}")
        self.lbl_device_badge.configure(
            bg="#065F46" if connected else "#7F1D1D",
            fg="#FFFFFF",
        )

    def _on_download_only(self) -> None:
        self._start_download_pipeline(flash_after=False)

    def _on_one_click_flash(self) -> None:
        self._start_download_pipeline(flash_after=True)

    def _start_download_pipeline(self, flash_after: bool) -> None:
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
                # 如果用户还没查过版本，先自动查一次最新版本以便明确文件夹名和 BL 位
                if ver_info is None or not ver_info.pda.startswith(model.replace("SM-", "")):
                    self._post_ui(lambda: self.var_status.set(f"步骤 1/4：查询 {model} ({csc}) 最新 U1 固件..."))
                    code, out = self._run_cmd(["check-update", "-m", model, "-r", csc])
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
                        self._on_version_selected()

                    self._post_ui(lambda p=parsed: sync_ver(p))

                assert ver_info is not None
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

                    code, _ = self._run_cmd(dl_args, track_progress=True)
                    if self._check_cancelled():
                        return
                    if code != 0:
                        self._post_ui(lambda: self.var_status.set("固件下载或解压失败，请查看日志（支持再次点击断点续传）"))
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
                    code, _ = self._run_cmd(["verify-md5", *[str(p) for p in fw_files.all_files()]])
                    if self._check_cancelled():
                        return
                    if code != 0:
                        self._post_ui(lambda: self.var_status.set("MD5 校验失败！固件包可能已损坏，请勾选「强制重下」后重试"))
                        return

                if not flash_after:
                    self._post_ui(lambda: self._set_progress(100))
                    self._post_ui(lambda d=out_dir: self.var_status.set(f"完成！U1 固件已下载并校验就绪：{d}"))
                    return

                # 刷机前在主线程弹窗让用户做最终安全确认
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

                self._execute_flash(
                    fw_files=fw_files,
                    backend=backend,
                    auto_reboot=auto_reboot,
                )
            finally:
                self._post_ui(lambda: self._set_busy(False))

        self._start_worker(worker)

    def _on_flash_local(self) -> None:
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
                f"目录：{folder}\n\n缺少以下文件：{', '.join(missing)}\n"
                "请确认目录中包含 BL_、AP_、CP_ 以及对应模式的 CSC_ / HOME_CSC_ 文件。",
            )
            return

        verify_md5 = self.var_verify_md5.get()
        auto_reboot = self.var_auto_reboot.get()
        backend = self.var_usb_backend.get()

        def worker() -> None:
            try:
                if verify_md5:
                    self._post_ui(lambda: self.var_status.set("正在校验本地四件套 MD5 完整性..."))
                    code, _ = self._run_cmd(["verify-md5", *[str(p) for p in fw_files.all_files()]])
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

                self._execute_flash(
                    fw_files=fw_files,
                    backend=backend,
                    auto_reboot=auto_reboot,
                )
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
        ver_line = (
            f"目标版本：{ver_info.pda}（BL位：{ver_info.bl_display}）\n"
            if ver_info
            else "目标版本：本地目录四件套\n"
        )
        assert fw_files.bl and fw_files.ap and fw_files.cp and fw_files.csc
        summary = (
            f"即将开始向手机刷入 U1 固件，请逐项核对：\n\n"
            f"目标型号：{model} ({csc})\n"
            f"{ver_line}"
            f"{wipe_tip}\n"
            f"USB 后端：{backend}\n\n"
            f"将刷入文件：\n"
            f"  • BL : {fw_files.bl.name}\n"
            f"  • AP : {fw_files.ap.name}\n"
            f"  • CP : {fw_files.cp.name}\n"
            f"  • CSC: {fw_files.csc.name}\n\n"
            f"点击「是」后程序将等待并识别已进入挖煤模式（Download Mode）的手机立即开刷，刷写期间切勿拔线！"
        )

        def ask() -> None:
            decision["ok"] = messagebox.askyesno("刷机前最终确认", summary, icon="warning")
            done_evt.set()

        self._post_ui(ask)
        done_evt.wait()
        return decision["ok"]

    def _execute_flash(
        self,
        fw_files: FirmwareFiles,
        backend: str,
        auto_reboot: bool,
    ) -> None:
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
        code, _ = self._run_cmd(flash_args, track_progress=True)
        self.flashing_now = False

        if self._check_cancelled():
            return

        if code == 0:
            self._post_ui(lambda: self._set_progress(100))
            self._post_ui(lambda: self._set_device_badge("刷机已完成", True))
            self._post_ui(lambda: self.var_status.set("刷机成功！手机正在重启，首次开机耗时 3–5 分钟请耐心等待。"))
            self._post_ui(
                lambda: messagebox.showinfo(
                    "刷机完成",
                    "U1 固件刷入成功！\n手机重启后首次开机较慢，请耐心等待进入激活向导。",
                )
            )
        else:
            self._post_ui(lambda: self.var_status.set("刷机失败，请查看日志（常见原因：BL 版本高于目标包、驱动异常或数据线松动）"))
            self._post_ui(
                lambda: messagebox.showerror(
                    "刷机失败",
                    "刷入过程中返回错误，请查看底部日志。\n\n"
                    "常见排查：\n"
                    "1. 检查手机屏幕红字是否提示 SW REV CHECK FAIL（BL 不可降级）；\n"
                    "2. 尝试切换 USB 后端（vcom / nusb）或更换主板后置 USB 口；\n"
                    "3. 已下载的四件套已保存在固件目录，也可直接用 Patched Odin 刷入。",
                )
            )

    def _check_cancelled(self) -> bool:
        if self.runner and self.runner.is_cancelled:
            self._post_ui(lambda: self.var_status.set("任务已被用户停止"))
            return True
        return False

    def _on_close(self) -> None:
        if self.busy:
            if not messagebox.askyesno("退出确认", "当前有任务正在运行，确定要停止并退出吗？"):
                return
            if self.runner:
                self.runner.cancel()
        self.root.destroy()


def main() -> None:
    enable_windows_dpi_awareness()
    root = tk.Tk()
    SamsungU1FlasherApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
