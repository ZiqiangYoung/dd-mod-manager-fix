# DD1 Mod Manager 状态检测补丁

针对本机 Windows 版 DD1 Mod Manager 0.9.22、Godot 4.7 和 Proton 11。补丁只替换后台检查游戏及 Steam 状态的路径。管理器与游戏仍由 Steam 的 262060 会话启动，管理器保持打开时 Steam 可能继续显示运行中，整次会话的云同步也可能等到关闭管理器后才触发。

## 使用

启动游戏和管理器的方式保持不变。可在管理器的 Godot 日志中搜索 `[DD1StatusFix] Native session gate installed`。需要排查状态时可以临时设置 `DD1_STATUS_TRACE=1`，日志会按次记录检查结果。

在本目录检查安装状态，执行 `python3 -B install.py status`。

关闭游戏和管理器后，执行 `python3 -B install.py uninstall` 可恢复原版并移除本补丁的 DLL。执行 `python3 -B install.py install` 可以在匹配的原版上重新安装。只有游戏目录中的 `DD1 Mod Manager Desktop.exe` 和 `dd1_status_probe.dll` 由安装程序写入。原版备份和校验信息保存在 `~/.local/share/dd1-status-fix/`。脚本会拒绝覆盖未知版本。

Steam 更新或验证游戏文件可能恢复原版。安装工具不会后台常驻或自动覆盖新版。如果管理器升级，先核对新版是否仍有问题，再适配新版。

## 实现

- `pack.py` 在本机从固定哈希的官方桌面程序构建补丁。复用原始脚本字节码，调整类缓存和资源映射，使原有会话控制器成为新脚本的基类。
- `SessionGate.gd` 使用原有的检测对象工厂接口，保留原来的状态有效期、启动互斥、占用清理和探测事件顺序。显式重试时允许原厂单次探测。创意工坊操作、云存档操作及游戏启动仍走官方实现。
- `status.cpp` 注册原生 Godot 扩展。Windows 进程快照和命名互斥锁由作用域自动释放。通过管理器自带的 Steam API 读取客户端状态，不初始化新的 Steam 会话。未能确认状态时阻止后台检测给出就绪结论。
- `gdextension_interface.h` 来自 Godot 4.4-stable 的官方 C ABI 接口，保留原 MIT 许可。构建脚本会验证头文件哈希。

## 构建和测试

使用 Zig 0.15.2 和 Python 3。运行 `bash build.sh` 生成扩展。不要分发本地生成的管理器程序或原版备份。

`python3 -B test_install.py ~/.local/share/dd1-status-fix/original-*.exe` 在临时目录检查安装、重复安装、回滚和未知版本保护。

`bash integration.sh` 使用临时 Proton 前缀，无界面运行原版和修复版。仅用同名测试程序短暂模拟游戏，检查游戏和互斥锁状态、空闲子进程数和 20,000 次加速检测。需要允许 Wine 系统调用和足够的 /tmp 空间。该测试不等于真实 Steam 会话的长时间运行。
