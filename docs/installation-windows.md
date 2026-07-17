# Windows 11安装与部署说明

## 1. 交付形式

A0交付物是 `height-sort-sim-0.6.0-a0-win11-x64.zip`。压缩包包含项目运行代码、配置、5个哈希锁定的Windows wheel、许可证文本和PowerShell脚本，不包含开发IDE、测试框架、编译器或CPython解释器。

不生成单文件EXE的原因是项目许可证门禁禁止GPL/AGPL打包工具；同时CPython使用PSF许可证，不在当前再分发白名单内。目标机需要单独安装CPython，由操作者接受其许可证。Python官方说明Windows提供面向应用本地部署的ZIP/安装包，但本项目本轮不再分发该运行时：[Python 3.13 Windows使用说明](https://docs.python.org/3.13/using/windows.html)。

## 2. 前置条件

- Windows 11 x64；
- CPython 3.13.14 x64，必须包含 `venv`、`pip`、Tcl/Tk；
- 支持OpenGL 3.3的显卡和驱动；
- PowerShell 5.1或更高版本；
- 目标目录可写，建议不要放在需要管理员权限的 `Program Files`；
- 局域网部署时允许配置的TCP端口通过Windows防火墙。

安装过程不需要Visual Studio、VS Code、PyCharm、Git或互联网。

## 3. 校验与解压

```powershell
Get-FileHash .\height-sort-sim-0.6.0-a0-win11-x64.zip -Algorithm SHA256
Expand-Archive .\height-sort-sim-0.6.0-a0-win11-x64.zip -DestinationPath C:\HeightSort
cd C:\HeightSort\height-sort-sim-0.6.0-a0-win11-x64
```

压缩包SHA-256位于同名 `.zip.sha256` 文件，所有内部文件哈希记录在 `release-manifest.json` 中。

## 4. 离线安装

```powershell
.\scripts\Install.ps1
```

如果Python没有注册到 `py.exe`：

```powershell
.\scripts\Install.ps1 -PythonExe C:\Python313\python.exe
```

安装脚本严格检查CPython 3.13.14、64位架构，建立包内私有 `.runtime`，并使用：

```text
--no-index --only-binary=:all: --require-hashes --find-links wheelhouse
```

因此不会访问PyPI，也不会解析到未锁定版本。安装结束会执行 `pip check` 和三个程序的独立启动检查，结果写入 `install-report.json`。

## 5. 配置

首次安装会从 `config/deployment.ps1.example` 创建 `config/deployment.ps1`。可设置：

- `HEIGHT_SORT_ENDPOINTS_FILE`：IP、REQ/REP端口、PUB/SUB端口、超时和重试；
- `HEIGHT_SORT_RUNTIME_FILE`：扫描周期、状态发布频率和日志级别；
- `HEIGHT_SORT_ROBOT_FILE`：机器人尺寸、关节限位、速度、加速度和关键位姿；
- `HEIGHT_SORT_SCENE_FILE`：输送速度、箱体尺寸、传感器、目标区、相机和物理步长；
- `HEIGHT_SORT_LOG_DIRECTORY`：消息JSONL目录。

单机默认使用 `127.0.0.1`。多机部署时，每个应用自己的 `bind` 可使用 `tcp://*:端口`，其他应用连接该机器的固定局域网IP。修改端口后必须同步Windows防火墙规则。

所有物理参数单位为米、千克、秒。修改JSON后先运行：

```powershell
.\.runtime\Scripts\python.exe -m plc_app --check
.\.runtime\Scripts\python.exe -m robot_app --check
.\.runtime\Scripts\python.exe -m visual_app --check
```

## 6. 启动与停止

三个程序分别启动：

```powershell
.\scripts\Start-PLC.ps1
.\scripts\Start-Robot.ps1
.\scripts\Start-Visual.ps1
```

一键启动和停止：

```powershell
.\scripts\Start-All.ps1
.\scripts\Stop-All.ps1
```

一键停止只处理本交付目录启动并记录的进程，不按名称终止其他Python程序。

## 7. 验收

```powershell
.\scripts\Run-Acceptance.ps1
.\scripts\Run-Performance.ps1
```

前者执行10项真实三进程场景；后者执行20轮高低箱交替、CPU/内存/消息延迟采样和10秒GUI帧率测量。
