# 测试策略

## 1. 测试层次

- 单元：Schema、序列/去重、PLC parser/IR/executor、FK/IK、限位、轨迹性质、碰撞原语、传感器和附着状态。
- 集成：真实 ZeroMQ 本机 TCP 端点，命令确认、重复、超时、重连、心跳和优雅退出；测试使用动态端口。
- 端到端：三个独立子进程和无渲染固定步仿真，验证高箱、低箱和六种故障场景。
- 演示冒烟：Windows GUI/3D 手工启动，检查摄像机、暂停、复位和日志。

## 2. 确定性规则

物理和控制测试使用虚拟时钟/固定步，不以 `sleep` 判断完成。随机测试固定 seed 并记录失败 seed。每个端到端周期使用独立 trace_id；断言日志中不存在跨 trace 的 Done、目标或命令复用。

## 3. A0 验收映射

| 场景 | 自动断言 |
|---|---|
| 高箱 | program=1/right，抓放顺序正确，robot_done + right_reached 后完成 |
| 低箱 | program=2/left，抓放顺序正确，robot_done + left_reached 后完成 |
| 未 Ready | 无 `robot.start` 或收到拒绝确认，周期不完成 |
| IK 失败 | robot/PLC Fault，周期不完成 |
| 碰撞 | 轨迹停止、Fault、周期不完成 |
| 掉落 | 即使 robot Done 也不完成 |
| 通信中断 | 超时进入安全状态；恢复后仍需人工 reset |
| 连续运行 | 高低交替20周期，20个唯一 trace，无死锁/重复启动/残留附着 |

## 4. 每阶段门禁

1. `python -m compileall` 成功；
2. 全部已存在的单元/集成/E2E测试执行，失败不得隐藏；
3. 三个入口分别实际启动或执行该阶段健康检查；
4. 记录命令、环境、通过/失败数、新增修改文件和未完成功能；
5. 涉及依赖时运行 wheel hash 和许可证核查。

阶段1使用 `scripts/run_phase1_checks.ps1` 执行依赖检查、编译、单元测试、真实TCP集成测试和三个入口检查。集成测试会使用动态端口，覆盖任意启动顺序、REQ/REP ACK、PUB/SUB、模拟传感器、无效JSON、重复ID、三个应用逐一重启、子进程强制终止和离线目标非阻塞发送。

阶段2使用 `scripts/run_phase2_checks.ps1` 执行同一回归门禁，并增加有限ST语法/类型、边沿、锁存、扫描控制、扫描日志、四类ST/梯形图转换、PLC服务联锁及真实ZeroMQ高低箱周期测试。GUI采用人工冒烟：实际启动三个窗口，确认PLC编辑器、变量监视表和按钮可响应后优雅关闭。

阶段3使用 `scripts/run_phase3_checks.ps1` 增加机器人配置、四目标FK/IK、多候选选解、不可达、关节限位、Ruckig连续性/速度/加速度、默认与注入碰撞、控制命令、20周期状态机和真实ZeroMQ ACK/连续状态发布测试。另执行 `robot_app --auto-test --cycles 20`，不依赖Tk、ZMQ或墙钟时间。

阶段4使用 `scripts/run_phase4_checks.ps1` 增加SI场景配置、高低箱高度检测、输送到装载位、六轴几何随关节值变化、夹爪附着/跟随/释放、左右目标到位、掉落抑制目标信号、场景碰撞和复位测试。真实TCP集成测试让visual_app向PLC发送传感器消息并接收robot_app关节/TCP/夹爪状态。另执行 `visual_app --auto-test --cycles 20` 和3秒OpenGL窗口冒烟，检查渲染上下文与优雅退出。

阶段5使用 `scripts/run_stage5_acceptance.ps1` 启动三个真实应用进程，覆盖高/低箱、未Ready、IK失败、碰撞、掉箱、目标缺失、300 ms传感器消息延迟、机器人Busy期间重启并人工复位恢复、20轮交替运行。每场景使用动态独立TCP端口、唯一trace、JSONL消息记录和自动时间线/网络延迟统计。`tests/end_to_end/test_stage5_real_processes.py` 是对应的opt-in unittest门禁，设置 `HEIGHT_SORT_RUN_E2E=1` 后执行。

阶段6先解析检查全部PowerShell脚本，再执行51项单元测试和9项真实TCP集成测试。发布ZIP解压到项目外新目录，由CPython 3.13.14 x64新建 `.runtime`，使用 `--no-index --only-binary --require-hashes` 从五个本地wheel安装；随后验证三个独立入口、一键启停、10项真实三进程验收和20轮性能场景。20轮结果为20/20完成，消息延迟均值0.22 ms、P95 1 ms，进程树合计峰值工作集122.836 MB；1280×760窗口在本机10秒采样平均58.608 FPS。该流程验证了干净目录和干净虚拟环境，但没有替代独立干净Windows 11系统/虚拟机复测。
