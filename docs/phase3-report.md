# 阶段3完成报告：六轴机器人仿真程序

## 1. 结论

阶段3已完成并停止在机器人范围内。机器人是项目自有参数化六连杆模型，不使用商业机器人CAD、网格、贴图或来源不明素材。已实现FK、多个候选解的IK、合理选解、关节/速度/加速度/jerk限制、Ruckig时间参数化、基础离散碰撞、抓放程序、完整控制状态机、业务ACK、连续状态发布、状态窗口和无界面自动测试。

未实现或声称实现真实3D场景、箱体物理、附着/释放、工业级连续碰撞、真实电机动力学或商业机器人指令集。

## 2. 配置验证与数值结果

`config/robot.json` 原有Home、Pick、LeftPlace和RightPlace参数全部可达，因此没有修改三个命名TCP位置或Home关节值。阶段3将配置的暂定标志改为false，并补充每轴jerk、IK、轨迹、动作和碰撞参数。

```text
Home:       position=0.000000 mm, orientation=0.000000 rad, candidates=13
Pick:       position=0.839474 mm, orientation=0.000794 rad, candidates=13
LeftPlace:  position=0.339700 mm, orientation=0.000596 rad, candidates=14
RightPlace: position=0.194840 mm, orientation=0.000376 rad, candidates=14
```

配置阈值为位置1.5 mm、姿态0.008 rad，四个目标全部通过。多解评分选择离当前关节最近的候选，并加入小权重关节中心惩罚。

## 3. 已实现功能

- JSON参数化六轴、基座、工具、命名目标、限制与碰撞配置；
- 依赖无关的三维向量、矩阵、四元数和6×6线性求解；
- 正运动学、世界坐标关节轴/原点及几何雅可比；
- 多初值阻尼最小二乘IK、候选去重和当前姿态优先选解；
- Ruckig 0.19.4本地点到点轨迹和10 ms采样；
- 逐样本关节、速度、加速度限制验证；
- 地面、非相邻连杆胶囊和AABB障碍离散碰撞；
- Home—PickApproach—Pick—闭夹爪—Lift—PlaceApproach—Place—开夹爪—Retreat—Home；
- 程序1向右、程序2向左；
- NotReady、Ready、Busy、Paused、Done、Fault；
- 暂停、继续、停止、急停、复位；
- IK失败、超限、碰撞、急停和活动程序中PLC心跳超时均锁存Fault，且不报告Done；
- `robot.start` 在Ready、预规划和碰撞验证后返回ACK；Busy命令被拒绝；
- 30 Hz关节、TCP、夹爪、执行状态和Ready发布；
- Tk机器人状态窗口、六轴状态表、TCP/步骤/进度及关节轨迹曲线；
- `--headless`网络服务与 `--auto-test --cycles N` 确定性自动模式。

## 4. 实际测试结果

环境：Windows 11 x64、CPython 3.13.14，执行日期2026-07-17。

```text
pip check: PASS（No broken requirements found）
compileall: PASS
单元测试: 39/39 PASS，0 FAIL
真实TCP集成测试: 8/8 PASS，0 FAIL
20周期无界面自动测试: PASS，20/20，约1.68秒，最终Ready
plc_app --check: PASS，phase=2
robot_app --check: PASS，phase=3
visual_app --check: PASS，phase=1
机器人GUI冒烟: 窗口实际出现并优雅退出，退出码0
机器人headless运行1秒: PASS，退出码0
```

集成测试覆盖阶段1/2全部回归，并新增：Ready后ACK启动、Busy命令拒绝、同一trace连续发布关节/TCP/夹爪/执行状态、Done，以及PLC心跳超时锁存 `COMM_TIMEOUT` Fault。

开发中曾发现Ruckig终点存在约 `10^-16` rad浮点尾差；实现改为在已验证的轨迹末端规范化为请求目标和零速度/加速度，最终门禁重新全量通过。最终失败项为0。

## 5. 复现命令

```powershell
cd D:\develop\Codex\CodexEKS\height-sort-sim
.\scripts\run_phase3_checks.ps1
```

机器人窗口和独立控制：

```powershell
.\.venv\Scripts\python.exe -m robot_app
```

20周期无界面测试：

```powershell
.\.venv\Scripts\python.exe -m robot_app --auto-test --cycles 20
```

无界面ZeroMQ机器人服务：

```powershell
.\.venv\Scripts\python.exe -m robot_app --headless --duration 10
```

三个窗口联调：

```powershell
.\scripts\start_all.ps1
```

## 6. 新增文件

```text
robot_app/robot/__init__.py
robot_app/robot/model.py
robot_app/robot/math3d.py
robot_app/robot/kinematics.py
robot_app/robot/trajectory.py
robot_app/robot/collision.py
robot_app/robot/controller.py
robot_app/service.py
robot_app/ui.py
tests/unit/test_robot_kinematics.py
tests/unit/test_robot_trajectory.py
tests/unit/test_robot_controller.py
tests/integration/test_robot_stage3.py
docs/robot-model.md
docs/phase3-report.md
scripts/run_phase3_checks.ps1
```

## 7. 修改文件

```text
config/robot.json
robot_app/__main__.py
shared/communication/node.py
README.md
docs/architecture.md
docs/coordinate-system.md
docs/license-audit.md
docs/testing.md
```

没有新增第三方依赖或模型素材。Ruckig、pyzmq和现有运行时均沿用锁定版本；`requirements.lock`未改变。Ruckig阶段3实际使用方式已补记到许可证审计。

## 8. 尚未完成与边界

- 碰撞采用胶囊、地面和AABB离散近似，不是连续或CAD级碰撞；
- 暂停/停止是A0仿真保持，不模拟真实制动距离或力矩；
- 复位在Home通过碰撞检查后重建Home仿真状态，不是实体机器人恢复流程；
- 未计算关节力矩、载荷变形、温度、摩擦或控制器伺服回路；
- 夹爪只发布开合与宽度，箱体附着关系属于阶段4；
- 机器人3D几何、输送线、箱体、物理和传感器空间检测仍未实现；
- 完整高低箱真实3D闭环、掉落和20周期三进程E2E留待后续阶段。

阶段3到此停止，未进入阶段4。
