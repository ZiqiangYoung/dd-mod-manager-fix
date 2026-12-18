# DD1 Mod Manager 状态检测补丁

适用于 **SteamOS / Linux 上通过 Proton 运行的 Windows 版 DD1 Mod Manager 0.9.22**。本机验证环境为 Godot 4.7 和 Proton 11。

补丁让后台状态检查在管理器进程内完成，避免空闲时反复启动 Workshop 辅助进程。手动重试仍可调用一次官方探测。游戏启动、创意工坊操作及云存档操作保留官方实现。

## 安装和恢复

需要 Python 3.11 或更高版本，仅使用标准库。以下命令都在项目根目录或解压后的 `dd1-status-fix/` 目录执行。

1. **查看现状**。默认只读，不需要预先编译。

   ```bash
   python3 -B install.py status
   ```

2. **准备扩展**。从源码使用时，安装 Zig 0.15.2 后执行 `bash build.sh`。本地打包脚本生成的压缩包已经包含 `.build/dd1_status_probe.dll`，可以跳过编译。
3. **关闭游戏和管理器**，确认状态为 `stock` 后安装。遇到不匹配的程序、依赖或现有 DLL 时，安装器会停止。

   ```bash
   python3 -B install.py install
   python3 -B install.py status
   ```

4. **验证运行**。看到 `installed` 后照常从 Steam 启动，在管理器的 Godot 日志中查找 `[DD1StatusFix] Native session gate installed`。临时设置 `DD1_STATUS_TRACE=1` 可记录每次探测，排查后取消该变量。
5. **恢复原版**。再次关闭游戏和管理器，运行以下命令。卸载保留备份，无需 Zig 或编译产物。

   ```bash
   python3 -B install.py uninstall
   python3 -B install.py status
   ```

| 状态 | 含义 |
| --- | --- |
| `stock` | 管理器与支持的原版一致，游戏目录中没有补丁 DLL |
| `installed` | 管理器和 DLL 都与此路径的安装记录一致。另看 `Original backup verified` 确认备份可用 |
| `unknown` | 文件版本未知、补丁不完整或与记录不匹配。检查路径和哈希，保留备份及安装记录 |

### 路径与保护措施

默认游戏目录为 `~/.local/share/Steam/steamapps/common/DarkestDungeon`。游戏目录中只会写入 `DD1 Mod Manager Desktop.exe` 和 `dd1_status_probe.dll`。原版备份、`install.json` 和锁文件保存在 `~/.local/share/dd1-status-fix/`。

其他 Steam 库可以显式指定路径。同一安装的所有命令都使用相同的两个目录。多份游戏各用独立的状态目录，放在游戏目录之外。

```bash
python3 -B install.py status \
  --game-dir "/mnt/games/steamapps/common/DarkestDungeon" \
  --state-dir "$HOME/.local/share/dd1-status-fix-external"
```

- 安装工具会校验管理器、Workshop 辅助程序和 Steam API 的 SHA-256。重复安装同一补丁不会重写管理器。
- Steam 更新或验证游戏文件可能恢复原版。若只剩下记录中的补丁 DLL，可运行 `uninstall` 清理。若厂商已更新管理器，保留新版并等待适配。不要用旧备份覆盖未知版本。
- 若安装中断，先检查 `status`。当文件仍与记录匹配时，可以运行 `uninstall` 恢复。备份丢失或损坏时，安装器会拒绝用它恢复管理器。
- 游戏和管理器仍属于 Steam 的 262060 会话。管理器保持打开时 Steam 可能继续显示运行中，云同步也可能等到关闭管理器后才触发。

## 开发与验证

| 命令 | 用途 |
| --- | --- |
| `python3 -B -m unittest discover -v` | 用合成样本运行离线测试，不依赖游戏、Zig 或 Wine |
| `bash check.sh` | 检查 Shell 语法、运行离线测试、交叉编译并核对 DLL 导出 |
| `bash check.sh --lint` | 额外执行 Ruff 和 clang-format，与 CI 一致 |
| `python3 -B test_install.py` | 使用本机原版、依赖和已构建的 DLL 在临时目录验证安装及恢复 |
| `bash integration.sh` | 重新编译并在临时 Proton 前缀运行四个无界面场景 |
| `bash scripts/package.sh` | 检查后生成 `dist/` 下的本地安装包及 SHA-256 文件 |

源码结构、工具安装、测试参数和打包说明见[开发指南](docs/development.md)。[验证记录](docs/verification.txt)包含本机观测值。压缩包只包含使用补丁所需的文件和文档。请勿分发本地生成的管理器程序、原版备份或游戏资源。
