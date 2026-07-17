# 阶段6 Windows打包、部署与A0验收报告

报告日期：2026-07-17（Asia/Shanghai）  
发布版本：`0.6.0-a0`  
目标平台：Windows 11 x64、CPython 3.13.14 x64

## 1. 验收结论

阶段6在当前Windows 11主机上的构建、项目外全新目录安装、全新虚拟环境离线安装、无IDE启动、自动测试、20轮连续流程和性能测量均通过。

**严格A0验收结论：未完全通过。** 需求第13项要求“在干净Windows 11环境重新安装和测试”。当前主机没有可用Windows Sandbox，且本次工作没有另一台Windows 11电脑或独立虚拟机，因此只验证了同一操作系统中的新目录和新 `.runtime`，不能把它表述为独立干净OS。除这一项外，本报告所列自动和本机部署项目均通过。获得独立Windows 11环境后，按第8节命令复测并归档结果即可关闭该缺口。

## 2. 交付形式与依赖

交付物为 `height-sort-sim-0.6.0-a0-win11-x64.zip`，包含项目运行源码、五个固定版本且固定SHA-256的Windows wheel、中文文档、许可证文本、清单和PowerShell脚本。交付物不包含Python运行时、IDE、pytest、Ruff、编译器、PyInstaller或Nuitka。

可交付文件列表：

- `dist/height-sort-sim-0.6.0-a0-win11-x64.zip`：离线部署包；
- `dist/height-sort-sim-0.6.0-a0-win11-x64.zip.sha256`：ZIP校验值；
- ZIP内 `release-manifest.json`：99个内部文件的大小和SHA-256；
- ZIP内 `THIRD_PARTY_NOTICES.txt` 与 `docs/third-party-manifest.json`：第三方许可证；
- ZIP内 `docs/installation-windows.md`、`docs/stage5-demo-manual.md`、`docs/troubleshooting.md` 与本报告：中文交付文档。

运行时依赖只有：

| 包 | 固定版本 | 主许可证 |
|---|---:|---|
| fastjsonschema | 2.21.2 | BSD-3-Clause |
| lark | 1.3.1 | MIT |
| pyglet | 2.1.15 | BSD-3-Clause |
| pyzmq | 27.1.0 | BSD-3-Clause；wheel内libzmq 4.3.5为MPL-2.0 |
| ruckig | 0.19.4 | MIT |

完整许可证原文、传递组件和源码获取说明位于根目录 `THIRD_PARTY_NOTICES.txt`、`docs/third-party-manifest.json` 和 `docs/license-audit.md`。

## 3. 安装与入口验证

实际从发布ZIP解压到项目外新目录，使用系统CPython新建 `.runtime`，全程通过 `--no-index --only-binary --require-hashes` 从随包wheelhouse安装。结果：

- 五个运行依赖安装成功，`pip check` 无损坏依赖；
- `plc_app --check`、`robot_app --check`、`visual_app --check` 全部返回0；
- `Start-PLC.ps1`、`Start-Robot.ps1`、`Start-Visual.ps1` 分别启动成功并在5秒冒烟窗口后优雅退出；
- `Start-All.ps1` 启动后六个配置端口全部监听，`Stop-All.ps1` 后监听数恢复为0；
- 未使用开发IDE或项目开发虚拟环境运行发布副本。

IP、端口、日志目录、通信运行参数、机器人配置和场景配置可通过 `config/deployment.ps1` 指定；模板为 `config/deployment.ps1.example`。

## 4. 自动测试结果

| 层次 | 结果 | 主要覆盖 |
|---|---:|---|
| PowerShell语法 | 11/11通过 | 安装、三个独立入口、一键启停、验收、性能、构建 |
| 单元测试 | 51/51通过 | 协议、配置覆盖、PLC AST/IR/扫描、梯形图往返、FK/IK、轨迹、碰撞、物理和传感器 |
| 集成测试 | 9/9通过 | 真实ZeroMQ ACK/PUB-SUB、去重、无效消息、超时重连及三个业务程序 |
| 发布包A0场景 | 10/10通过 | 两个正常场景、六类故障/缺失、消息延迟、进程重启和20轮 |

10项发布包场景结果：

| 场景 | 结果 | 完成周期/安全结果 |
|---|---|---|
| 高箱向右 | 通过 | 完成1轮 |
| 低箱向左 | 通过 | 完成1轮 |
| 机器人未Ready | 通过 | `ROBOT_NOT_READY`，0轮错误完成 |
| 逆运动学失败 | 通过 | `IK_FAILED`，0轮错误完成 |
| 机器人碰撞 | 通过 | `COLLISION`，0轮错误完成 |
| 箱体掉落 | 通过 | `BOX_DROPPED`，0轮错误完成 |
| 目标传感器未触发 | 通过 | `TARGET_TIMEOUT`，0轮错误完成 |
| ZMQ延迟300 ms | 通过 | 完成1轮 |
| robot_app中途重启 | 通过 | 检出通信故障，人工复位后恢复并完成1轮 |
| 高低箱交替20轮 | 通过 | 20/20，唯一trace，无重复完成 |

## 5. 性能记录

性能场景使用发布副本中的真实 `plc_app`、`robot_app` 和 `visual_app` 无渲染进程完成20轮，并以0.5秒间隔统计Windows进程树；FPS另用真实OpenGL窗口测量。

| 指标 | 实测值 |
|---|---:|
| 20轮业务耗时 | 58.921 s |
| 消息延迟样本 | 47,363 |
| 消息延迟均值 / P50 / P95 / 最大 | 0.22 / 0 / 1 / 45 ms |
| 三应用进程树合计峰值工作集 | 122.836 MB |
| PLC平均CPU（整机28逻辑核口径） | 0.345% |
| 机器人平均CPU（整机口径） | 0.923% |
| 3D无渲染进程平均CPU（整机口径） | 0.434% |
| 3D窗口分辨率与采样 | 1280×760，586帧/9.982 s |
| 平均FPS | 58.608 |
| 平均 / P95帧时间 | 17.062 / 17.585 ms |

以上为当前机器、加速仿真和场景复杂度下的观测值，不是跨硬件性能保证。

## 6. 许可证与打包决策

- PyInstaller主体采用GPL-2.0并有分发例外，但项目规则明确禁止直接引入GPL，因此未采用。
- Nuitka主许可证为AGPL-3.0，未采用。
- CPython采用PSF License，不在需求明确的再分发白名单内，因此发布包不携带解释器。
- pyzmq wheel内libzmq按MPL-2.0处理：保留许可证并提供与4.3.5对应的源码地址；项目未修改MPL覆盖文件。
- 许可证生成工具会核对实际安装版本并从发行版元数据复制许可证原文，版本不一致时构建失败。

## 7. 已知限制

1. 尚未在另一套独立干净Windows 11系统或虚拟机完成复测，这是严格A0唯一未通过项。
2. 交付不是单文件EXE；目标机必须先安装指定的CPython 3.13.14 x64。
3. A0 3D为代码生成基础几何和自有确定性物理，不是Bullet高保真物理，也不包含KUKA CAD、控制器或品牌资产。
4. 性能数据来自一台28逻辑核主机；显卡、远程桌面、垂直同步和窗口遮挡会影响FPS。
5. `Stop-All.ps1`只停止同一次 `Start-All.ps1` 记录的发布目录内进程；独立入口启动的窗口应在窗口中关闭。
6. 局域网部署仍需为配置端口建立Windows防火墙规则，并保持各机器配置一致。

## 8. 复现命令

在发布ZIP解压目录执行：

```powershell
Set-ExecutionPolicy -Scope Process Bypass
.\scripts\Install.ps1 -PythonExe C:\Path\To\Python313\python.exe
.\scripts\Start-All.ps1
.\scripts\Stop-All.ps1
.\scripts\Run-Acceptance.ps1
.\scripts\Run-Performance.ps1
```

独立干净Windows 11复测时，应记录Windows版本、Python安装来源、显卡和驱动、安装报告、10项验收汇总、性能汇总、ZIP SHA-256及是否联网。不得复用开发机 `.venv`。

## 9. 阶段6新增和修改文件

新增：

- `THIRD_PARTY_NOTICES.txt`
- `config/deployment.ps1.example`
- `deployment/windows/Install.ps1`
- `deployment/windows/Set-DeploymentEnvironment.ps1`
- `deployment/windows/Start-App.ps1`
- `deployment/windows/Start-PLC.ps1`
- `deployment/windows/Start-Robot.ps1`
- `deployment/windows/Start-Visual.ps1`
- `deployment/windows/Start-All.ps1`
- `deployment/windows/Stop-All.ps1`
- `deployment/windows/Run-Acceptance.ps1`
- `deployment/windows/Run-Performance.ps1`
- `docs/installation-windows.md`
- `docs/troubleshooting.md`
- `docs/phase6-report.md`
- `docs/third-party-manifest.json`
- `scripts/build_release.ps1`
- `tests/unit/test_config_overrides.py`
- `tools/build_release.py`
- `tools/generate_third_party_notices.py`

修改：

- `README.md`
- `pyproject.toml`
- `shared/config/loader.py`
- `tools/run_stage5_e2e.py`
- `visual_app/ui.py`
- `docs/license-audit.md`
- `docs/testing.md`

## 10. A1建议

1. 先在独立干净Windows 11虚拟机建立可重复CI快照，关闭A0最后验收缺口。
2. 在许可审计通过后评估Panda3D/Bullet最小运行链，增加连续碰撞、约束和掉落真实性；保留当前确定性后端作为自动测试模式。
3. 品牌机器人应采用合法授权的KUKA模型与接口适配层；非商业使用并不会自动免除CAD、商标、软件或素材许可证义务。
4. 为PLC编辑器增加图形化梯形图画布，但继续以统一IR为唯一执行语义。
5. 增加多机部署向导、Windows防火墙检查、时钟偏差监测、日志压缩和长期运行测试。
6. 增加安装包签名、发布清单签名和SBOM；若需要EXE，先书面确认允许的打包器许可证边界。
