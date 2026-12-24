# dd-mod-manager-fix

修复在 SteamOS / Linux 下通过 Proton 运行 **DD1 Mod Manager 0.9.22** 时的三个问题。

- `fd-range` 将后台 Steam 状态轮询交给管理器进程内的 GDExtension 探针 `ddfix_fd_probe.dll`，避免文件描述符超出 Linux `select()` 的范围。
- `powershell-shim` 修复 **Launch Game** 按钮无法启动游戏的问题。原生 `powershell.exe` 仅桥接管理器发出的 `Start-Process` 命令（UTF-16LE 文本经 Base64 编码），不提供完整的 PowerShell 解释器。安装时仅在指定的 Proton 前缀中设置 `HKCU\Software\Wine\DllOverrides\powershell.exe=native`。
- `workshop-ready` 防止 **Launch Game** 在 Steam Workshop 初始化完成前自动读档。仅使用本地模组时，启动流程不变。

需要 Python 3.11+。首次 `install` 会用 Zig 0.15.2 自动交叉编译到 `build/`，已有所需文件时跳过编译。`status` 和 `uninstall` 无需 Zig。

优先使用环境变量 `ZIG` 指定的可执行文件。未设置时先查找 `PATH`，再查找 `~/.local/bin/zig`。

## 使用

先关闭 Darkest Dungeon 和管理器，在项目根目录检查状态。

```bash
./dd-mod-manager-fix status    # 等同于 ./dd-mod-manager-fix
```

每项修复单独显示状态。

- `stock` 尚未安装。安装前请确认版本兼容。
- `installed` 已安装并通过校验，无需重复安装。
- `unknown` 无法确认状态，请保留备份，检查路径、管理器和游戏版本以及安装记录。

正常查询时，三种状态的退出码均为 `0`。只有必需路径缺失或发生 I/O 错误时，`status` 才返回首个错误的 `errno`（超出 `1–125` 时返回 `1`）。

查询、安装和卸载默认对三项修复生效。`install` 按 `fd-range` → `powershell-shim` → `workshop-ready` 的顺序安装，`uninstall` 按相反顺序卸载。

```bash
./dd-mod-manager-fix install      # 备份原版管理器并安装
./dd-mod-manager-fix status       # 确认三项均为 installed 后可从 Steam 启动
```

用 `--only` 指定要操作的修复，可重复使用。分开操作时，先安装 `powershell-shim`，再安装 `workshop-ready`。卸载时先移除 `workshop-ready`，再移除 `powershell-shim`。

若重建了 Proton 前缀，请等 Steam 创建新前缀后运行 `status`，检查两项前缀内的修复及其安装记录。

## Workshop 自动读档保护

`workshop-ready` 依赖 `powershell-shim` **0.3.0**，目前仅支持已验证的 **Steam Win64 Build 27064903**。安装时只读校验 `_windows/win64/` 下的 `Darkest.exe` 和 `SDL2.dll`。游戏更新到未知版本后，已安装的 `workshop-ready` 会显示为 `unknown`，仍可单独卸载。

游戏版本不受支持时，可只安装前两项。

```bash
./dd-mod-manager-fix install --only fd-range --only powershell-shim
```

启用保护后，管理器通过 `-skipfeflow -profile <slot> -mod_profile <json>` 启动游戏时，`powershell-shim` 会检查模组配置。若包含 Steam 模组，启动时先移除 `-skipfeflow`，仅为游戏子进程设置 `SDL_DYNAMIC_API`，由 SDL2 加载前缀内的独立组件。若该变量已有非空值、组件缺失或配置无效，则不覆盖该变量，也不自动读档。

组件仅在进程内接管一个状态切换调用点，成功后才恢复自动读档。它不修改磁盘上的 `Darkest.exe` 或游戏目录中的任何文件，不代理系统 DLL，也不占用 `dd-skin-framework` 使用的 `winmm.dll`。若调用点已被占用，游戏停在主菜单。

首次自动读档时，状态机暂缓 `21 → 1` 的切换，等待 Steam Workshop 就绪并确认所需 Steam 模组全部可用。若 15 秒内仍未就绪，或确认缺少必需模组，组件会取消本次自动读档，记录原因并通过 `SDL_QUIT` 请求游戏正常退出。

## 卸载与帮助

```bash
./dd-mod-manager-fix uninstall    # 恢复原版管理器和 Wine 设置，保留备份
./dd-mod-manager-fix --help       # 查看参数和默认路径
./dd-mod-manager-fix --version    # 查看版本
```

## 路径与文件

游戏目录和 Proton 前缀可分别指定。使用其他 Steam 库时，请在每条命令中加上相应参数。

| 参数 | 用途 | 默认值 |
| --- | --- | --- |
| `--game-dir` | 游戏目录 | `~/.local/share/Steam/steamapps/common/DarkestDungeon` |
| `--prefix` | Proton 前缀 | `~/.local/share/Steam/steamapps/compatdata/262060/pfx` |
| `--state-dir` | 备份和安装记录 | `~/.local/share/dd-mod-manager-fix/` |
| `--wine` | Proton 的 Wine 可执行文件 | 根据前缀中的原版 PowerShell 符号链接自动查找 |

请将 `--state-dir` 放在游戏目录和 Proton 前缀之外。该目录保存原版管理器备份 `original-<sha256>.exe` 和安装记录 `fd-range.json`、`powershell-shim.json`、`workshop-ready.json`。

`workshop-ready` 安装在 `<prefix>/drive_c/DDModManagerFix/workshop-ready/`，包含启用配置 `active.json` 和运行时组件 `v1/ddfix_workshop_ready.dll`。

排查启动问题时，先查看启动日志，再查看运行时日志。启动管理器前设置环境变量 `DDFIX_TRACE=1` 可记录额外的诊断信息。

- 启动日志 `<prefix>/drive_c/users/steamuser/AppData/Local/dd-mod-manager-fix/powershell-shim.log`
- 运行时日志 `<prefix>/drive_c/users/steamuser/AppData/Local/dd-mod-manager-fix/workshop-ready.log`

## 开发与验证

Ruff 和 clang-format 的版本见 `tools/requirements-dev.txt`。

```bash
bash tools/check.sh --lint    # 检查代码和格式，运行单元测试并验证构建产物
bash tools/integration.sh     # 默认在新建的临时 Proton 前缀中运行全部集成测试
```

集成测试可用 `--suite` 选择 `all`（默认）、`fd-range`、`powershell-shim` 或 `workshop-ready`。

`fd-range` 默认使用原版管理器备份和离线测试组件，也可用 `--original` 指定原版管理器。`workshop-ready` 将原版 `SDL2.dll` 复制到临时目录，使用合成宿主和隔离存档验证自动读档保护。
