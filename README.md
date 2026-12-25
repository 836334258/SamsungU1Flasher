# SamsungU1Flasher

三星美版 **U → U1 公开无锁版本** 一键查询、下载、校验、线刷与 **免 Root ADB / Shizuku 工具箱**（Windows 单文件桌面版）。  
底层封装 [`topjohnwu/samloader-rs`](https://github.com/topjohnwu/samloader-rs)（v3.0.0）与 Google 官方最小化 **ADB Platform Tools**，单文件开箱即用。

## 核心功能

### 1. U1 刷机与常用手机连接检测
- **一键全面连接检测**：自动检查 Windows 三星 USB 驱动与 COM/ADB 端口状态、识别手机处于「开机 ADB / 挖煤 Download Mode / 未连接」状态。
- **ADB 自动读机与 BL 防回滚比对**：手机开机打开 USB 调试插线后，一键自动读取真实型号、当前 CSC、Android 版本、当前版本号与 **BL 二进制位**，自动填入型号输入框并在刷机前自动比对目标 U1 固件的 BL 位，防止触发 `SW REV CHECK FAIL`。
- **型号自动映射 U1**：输入 `F936U` / `SM-F936U` / `S928U` 等自动转换为美版公开无锁 `U1` 型号，默认区域 `XAA`（支持切换其他 CSC）。
- **流式下载解密、校验与一键线刷**：按需仅提取 `BL`、`AP`、`CP`、`CSC`（或 `HOME_CSC`），自动复用本地完整四件套、刷前 MD5 校验、二次确认后等待挖煤自动刷入，并支持本地目录直接刷机。

### 2. 免 Root 工具箱（Shizuku / ADB）
- **一键激活 Shizuku 服务**：适用于美版 U/U1 等锁 BL 机型（不解 BL、不熔断 Knox），插线一键激活后可配合 Scene、冰箱、雹(Hail)、黑阈、App Ops 等实现深度系统管理。
- **常用三星免 Root 快捷操作**：查看 CSC/运营商详细属性、导出设备完整属性快照、安全停用(冻结)/恢复应用包、一键安装本地 APK、调整过渡动画速度（0.5x / 1.0x）、开启无线 ADB (5555)、快捷重启（普通 / Recovery / 挖煤）及自定义 `adb shell` 执行。

## 使用步骤（开箱即用 `.exe`）

1. 在 Windows 上安装三星官方 USB 驱动（Samsung Android USB Driver）。
2. 双击运行 `dist/SamsungU1Flasher.exe`（已内置 `samloader.exe` 和 `adb.exe`，无需安装 Python）。
3. （推荐）手机开机打开「开发者选项 → USB 调试」连线后，点击 **「一键全面检测」** 或 **「ADB 读机并自动填型号」**。
4. 点击 **「查询 U1 版本」**，确认提示 **「✓ BL 校验通过」**。
5. U 跨刷 U1 建议保持默认 **「CSC（清空数据）」**，提前备份数据后点 **「一键下载并刷入 U1」**，可用 **「ADB 重启进挖煤」** 进入 Download Mode 自动开刷。

## 重要注意事项

- **BL 防降级限制**：三星严禁 Bootloader 降级。手机当前 BL 位必须 ≤ 目标 U1 固件 BL 位才能刷入。
- **跨刷请用 `CSC`**：从运营商 U 版转公开无锁 U1 时使用 `HOME_CSC` 极易卡开机或残留运营商配置，强烈建议备份后刷 `CSC`。
- **刷 U1 不能解网络锁**：若设备存在运营商 SIM 网络锁，刷成 U1 仅去除运营商预装与开机动画，不会解除网络锁。
- **关于美版临时 Root**：美版 U/U1（高通骁龙）Bootloader 永久锁定且无 Fastboot 模式，新系统（如 Android 14/15/16）无通用临时 Root，日常冻结/精简请使用内置的 **Shizuku 免 Root 激活**。

## 从源码自行打包

```powershell
# 自动下载最新 samloader.exe + Google 官方最小化 ADB，并打包单文件 dist\SamsungU1Flasher.exe
.\build.ps1
```
