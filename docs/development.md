# 开发指南

## 目录和依赖

| 位置 | 职责 |
| --- | --- |
| `install.py` | 命令行参数、错误信息和退出码 |
| `dd1_status_fix/config.py` | 受支持版本的文件名、默认目录和 SHA-256 |
| `dd1_status_fix/pack.py` | 校验 PE 和内嵌 Godot PCK，更新脚本映射与目录 |
| `dd1_status_fix/files.py`、`installer.py` | 文件校验、原子替换、安装记录、锁和恢复 |
| `godot/` | 会话控制器脚本及 GDExtension 描述文件 |
| `native/` | Windows x86-64 原生进程、互斥锁和 Steam 状态探测 |
| `third_party/godot/` | Godot 4.4-stable C ABI 头文件及校验值，头文件保留 MIT 许可 |
| `tests/`、`tests/integration/` | 离线样本、回归用例及需要本机游戏文件的 Proton 场景 |

开发环境为 Linux、Bash、Python 3.11+、GNU coreutils、GNU binutils 和 Zig 0.15.2。Zig 版本来自 `.zig-version`。CI 根据 [Zig 官方下载清单](https://ziglang.org/download/index.json)中的 SHA-256 校验 Linux x86-64 工具链。更新 Zig 时同步更新工作流中的校验值。

```bash
# Zig 已在 PATH 时直接运行
bash check.sh

# 或显式指定可执行文件
ZIG=/opt/zig/zig bash build.sh
```

`build.sh` 编译前验证 Godot 头文件，将中间文件放在 `.build/`，成功后替换 DLL。可以通过 `ZIG_GLOBAL_CACHE_DIR` 指定其他缓存目录。`--with-tests` 还会生成用于模拟游戏和互斥锁的 `.build/TestHolder.exe`。

需要格式检查时安装锁定版本的开发工具。普通构建、安装和离线测试无需这些 Python 包。

```bash
python3 -m venv .build/tools
.build/tools/bin/python -m pip install --only-binary=:all: -r requirements-dev.txt
bash check.sh --lint
```

自动格式化可运行 `.build/tools/bin/ruff format .` 和 `.build/tools/bin/clang-format -i native/status.cpp tests/integration/test_process.c`。请保留第三方头文件原始字节。打包进管理器的 GDScript 和扩展描述使用 LF 换行。

## 状态检测和安装流程

打包器只接受受支持的原版哈希，保留原始脚本字节码，将原会话控制器映射为 `DD1OriginalGate.gd`。新的 `SessionGate.gd` 继承它并替换探测对象工厂，保留原来的有效期、启动互斥、占用清理和事件顺序。

原生扩展读取 Windows 进程快照和命名互斥锁，并从管理器自带的 Steam API 查询客户端状态。它不初始化新的 Steam 会话。若进程、锁或客户端状态无法确认，后台探测不会报告就绪。

修改前，安装器在状态目录加排他锁，核对文件、进程和备份。安装记录先于 DLL 和管理器写入。每个文件单独在同目录暂存、校验并原子替换。替换失败时尝试恢复已知文件。进程被强制终止时可能留下部分安装，可凭记录卸载。状态查询不创建目录或锁文件。

## 分层测试

1. `python3 -B -m unittest discover -v` 用自行构造的 PE/PCK 及临时目录验证打包、版本保护、权限恢复、失败回滚和集成日志判定。CI 使用 Python 3.11 和 3.14 执行 `bash check.sh --lint`，无需 Steam 文件。
2. `python3 -B test_install.py [原版管理器路径] [--game-dir 游戏目录]` 从本机复制原版、辅助程序和 API 到临时目录。先运行 `bash build.sh` 或使用带 DLL 的安装包。未指定原版路径时优先查找默认状态目录里的原版备份，其次查找游戏目录。
3. `bash integration.sh` 需要本机游戏目录、已初始化的 262060 Proton 前缀、Wine 所需的系统调用和足够的 `/tmp` 空间。先关闭游戏和管理器。测试建立临时 HOME 和前缀，复制所需系统文件及注册表，使用模拟进程和锁，不启动实际游戏。临时前缀用于隔离测试数据，Wine 仍有宿主用户的文件访问权限。

```bash
bash integration.sh --cases baseline scenario
bash integration.sh --cases stress idle
bash integration.sh --help
```

可通过 `--game-dir`、`--original`、`--prefix`、`--wine` 指定本机路径。`--prefix` 传入含 `drive_c` 的 `pfx` 目录。默认执行全部场景。

| 场景 | 判定 |
| --- | --- |
| baseline | 原版 540 帧，观察到至少 4 次辅助程序状态请求 |
| scenario | 补丁版 660 帧，依次观察到就绪、游戏运行、就绪、锁占用、就绪，无辅助程序启动 |
| stress | 连续 20,000 次检查，验证事件顺序、状态一致性和每 2,000 次采样的 Godot 对象数 |
| idle | 补丁版 2,800 帧，始终就绪，无辅助程序启动 |

各场景都会检查退出码和 Godot 错误。可读取 `/proc` 时还会报告文件描述符数量、最大编号和内存映射数，便于人工比较。压力场景关闭 Wine 进程跟踪。真实 Steam 会话中的长时间运行仍需单独验证。

## 本地打包

`bash scripts/package.sh` 使用 GNU tar 和 gzip 生成固定成员、时间戳和所有者的安装包。脚本只打包清单中列出的文件，排除测试 EXE、Steam 文件、用户状态和 Zig 缓存。它不会上传文件。

```bash
cd dist
sha256sum -c dd1-status-fix-mm-0.9.22.tar.gz.sha256
tar -xzf dd1-status-fix-mm-0.9.22.tar.gz
cd dd1-status-fix
python3 -B install.py status
```
