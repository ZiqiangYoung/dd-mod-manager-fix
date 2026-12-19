# dd-mod-manager-fix

修复 SteamOS / Linux 下通过 Proton 运行 **DD1 Mod Manager 0.9.22** 时，后台状态检查可能导致的文件描述符超出 `select()` 范围的问题。

需要 Python 3.11+。首次安装会用 Zig 0.15.2 自动编译到 `build/`，查询和卸载无需 Zig。

## 使用

先关闭游戏和管理器，在项目根目录检查状态。

```bash
./fix-proton-fd-range-overflow status
```

若显示 `installed`，无需重新安装。若显示 `unknown`，请保留备份并检查游戏路径和管理器版本。

若显示 `stock`，运行以下命令安装补丁并确认结果。

```bash
./fix-proton-fd-range-overflow install     # 备份原版并安装补丁
./fix-proton-fd-range-overflow status      # installed 表示安装成功，可从 Steam 启动
```

## 卸载与帮助

```bash
./fix-proton-fd-range-overflow uninstall   # 恢复原版，保留备份
./fix-proton-fd-range-overflow --help      # 查看参数和默认路径
./fix-proton-fd-range-overflow --version   # 查看补丁版本
```

使用其他 Steam 库时，每条命令都加上 `--game-dir "/路径/steamapps/common/DarkestDungeon"`。

备份默认保存在 `~/.local/share/dd-mod-manager-fix/`。可用 `--state-dir` 指定游戏目录外的其他位置。
