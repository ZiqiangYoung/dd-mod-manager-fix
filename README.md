# dd-mod-manager-fix

修复在 SteamOS / Linux 下通过 Proton 运行 **DD1 Mod Manager 0.9.22** 时的两个问题。

- `fd-range` 将后台 Steam 状态轮询交给管理器进程内的 GDExtension 探针 `ddfix_fd_probe.dll`，避免文件描述符超出 Linux `select()` 的范围。
- `powershell-shim` 修复 **Launch Game** 按钮无法启动游戏的问题。原生 `powershell.exe` 仅桥接管理器发出的 `Start-Process` 命令（UTF-16LE 文本经 Base64 编码），不提供完整的 PowerShell 解释器。安装时仅在指定的 Proton 前缀中设置 `HKCU\Software\Wine\DllOverrides\powershell.exe=native`。

需要 Python 3.11+。首次 `install` 会用 Zig 0.15.2 自动交叉编译到 `build/`，已有所需文件时跳过编译。`status` 和 `uninstall` 无需 Zig。

优先使用环境变量 `ZIG` 指定的可执行文件。未设置时先查找 `PATH`，再查找 `~/.local/bin/zig`。

## 使用

先关闭 Darkest Dungeon 和管理器，在项目根目录检查状态。

```bash
./dd-mod-manager-fix status    # 等同于 ./dd-mod-manager-fix
```

每项修复单独显示状态。

- `stock` 尚未安装，可运行 `install`。
- `installed` 已安装并通过校验，无需重复安装。
- `unknown` 无法确认状态，请保留备份，检查路径、管理器版本和安装记录。

正常查询时，三种状态的退出码均为 `0`。只有必需路径缺失或发生 I/O 错误时，`status` 才返回首个错误的 `errno`（超出 `1–125` 时返回 `1`）。

查询、安装和卸载默认对两项修复生效。只操作一项时，加上 `--only fd-range` 或 `--only powershell-shim`。`--only` 可重复使用。

```bash
./dd-mod-manager-fix install      # 备份原版管理器并安装
./dd-mod-manager-fix status       # 确认两项均为 installed 后可从 Steam 启动
```

若删除或重建了 Proton 前缀，请等 Steam 重新创建前缀后再运行以下命令。

```bash
./dd-mod-manager-fix install --only powershell-shim
```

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

请将 `--state-dir` 放在游戏目录和 Proton 前缀之外。该目录保存原版管理器备份 `original-<sha256>.exe` 和安装记录 `fd-range.json`、`powershell-shim.json`。

`powershell-shim` 的启动日志默认位于 `<prefix>/drive_c/users/steamuser/AppData/Local/dd-mod-manager-fix/powershell-shim.log`。

## 开发与验证

Ruff 和 clang-format 的版本见 `tools/requirements-dev.txt`。

```bash
bash tools/check.sh --lint    # 检查代码和格式，运行单元测试并验证构建产物
bash tools/integration.sh     # 在临时前缀副本中运行全部集成测试
```

集成测试可用 `--suite` 选择 `all`（默认）、`fd-range` 或 `powershell-shim`。
