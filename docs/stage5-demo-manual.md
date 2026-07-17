# PLC高度分拣A0演示操作手册

## 1. 环境准备

已验证环境为Windows 11 x64、CPython 3.13.14 x64。解压发布ZIP后首次运行：

```powershell
cd C:\HeightSort\height-sort-sim-0.6.0-a0-win11-x64
.\scripts\Install.ps1 -PythonExe C:\Path\To\Python313\python.exe
```

## 2. 一键启动三个窗口

```powershell
.\scripts\Start-All.ps1
```

也可以按任意顺序分别运行：

```powershell
.\scripts\Start-PLC.ps1
.\scripts\Start-Robot.ps1
.\scripts\Start-Visual.ps1
```

等待PLC、机器人和3D窗口的对端状态显示“在线”。机器人位于输入输送线末端外侧 `X=1.30 m`，绕世界 `Z` 轴旋转180°朝向来料；Home时机械臂抬高并收回，TCP约为 `(1.152, 0.000, 1.215) m`，不占用输送通道。

## 3. 正常闭环演示

在3D窗口中操作：

- 按 `H` 生成高箱。预期PLC选择程序1/right，机器人抓取后放到右侧（世界 `-Y`），目标到位且机器人回Home后PLC完成并自动复位。
- 按 `L` 生成低箱。预期PLC选择程序2/left，机器人放到左侧（世界 `+Y`），随后完成并自动复位。
- 按空格暂停/继续3D场景；按 `R` 广播人工复位；鼠标左键拖动旋转视角，滚轮缩放。

观察点：

1. PLC变量表中的 `program_no`、`sort_left`、`sort_right`、`robot_done`、`target_reached`；
2. 机器人窗口中的Ready/Busy/Done、当前动作、六轴、TCP、夹爪和轨迹曲线；
3. 3D窗口中的 `trace_id`、高度/装载/左右目标传感器、箱体附着与释放；
4. PLC仅在同一 `trace_id` 下同时收到Robot Done和正确目标到位后发布 `cycle.complete`。

## 4. 自动验收与故障注入

运行全部10个真实进程场景：

```powershell
.\scripts\Run-Acceptance.ps1
```

运行单项：

```powershell
.\.runtime\Scripts\python.exe -m tools.run_stage5_e2e --scenario high_right
.\.runtime\Scripts\python.exe -m tools.run_stage5_e2e --scenario robot_collision
.\.runtime\Scripts\python.exe -m tools.run_stage5_e2e --scenario alternating_20
```

可用场景为 `high_right`、`low_left`、`robot_not_ready`、`ik_failure`、`robot_collision`、`box_drop`、`target_missing`、`zmq_delay`、`robot_restart` 和 `alternating_20`。每项都启动真实 `plc_app`、`robot_app`、`visual_app` 子进程，使用独立动态TCP端口；最终流程不使用Mock。

默认结果写入 `logs/stage6/acceptance-<时间>/`。`stage5-summary.json` 是汇总，场景目录中的 `scenario-report.json`、`visual-result.json`、`messages/*.jsonl` 可还原每个 `trace_id` 的完整时间线。

## 5. 演示视频录制步骤

1. 将三个窗口排列为PLC左上、机器人左下、3D窗口右侧；确保3D窗口仍有键盘焦点。
2. 按 `Win+Alt+R` 使用Windows Xbox Game Bar开始录制；若该功能未启用，可使用Windows“截图工具”的屏幕录制。
3. 先录制高箱：在3D窗口按 `H`，等待箱体右分拣、机器人回Home和PLC完成。
4. 再录制低箱：按 `L`，等待左分拣完整结束。
5. 可关闭机器人窗口约3秒，展示其余程序通信超时；运行 `Start-Robot.ps1` 重新启动机器人后，在3D窗口按 `R` 人工复位，再运行一轮。
6. 再按 `Win+Alt+R` 停止录制。视频中应同时保留三个状态窗口和唯一 `trace_id`。

## 6. 安全与边界

Fault后不会自动报告完成。通信恢复只恢复连接状态，必须人工复位后才允许新周期。A0使用自有参数化六轴几何和基础确定性物理，不代表KUKA控制器、商业CAD精度或安全认证。
