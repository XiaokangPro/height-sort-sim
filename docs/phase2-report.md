# 阶段2完成报告：PLC电气逻辑程序

## 1. 结论

阶段2已完成并停止在PLC范围内。有限ST/SCL文本和有限梯形图模型共用同一个PLC IR及扫描执行器；PLC窗口、无界面PLC服务和自动测试也共用同一业务服务。未实现或声称实现完整IEC 61131-3、机器人运动学、机器人轨迹或真实3D生产线。

当前可演示高箱和低箱的PLC通信闭环：3D通信窗口发送模拟高度与装载信号，PLC扫描程序选择program 1/right或program 2/left，通过ZeroMQ启动机器人；机器人与3D窗口在本阶段只模拟Done和目标到位。PLC仅在同一trace、同一箱体、方向匹配且Done与Target同时成立时发布一次完成消息。

## 2. 已实现

- Lark词法/语法分析、带行列的诊断、AST及类型检查；
- `BOOL`、`INT`、`REAL`，三类变量区，赋值、IF/ELSIF/ELSE、AND/OR/NOT、六类比较；
- `R_TRIG`、`F_TRIG` 的调用点独立历史，SET/RESET锁存；
- 20 ms配置化固定周期扫描、运行、暂停、单步、复位、Fault状态和JSONL扫描日志；
- 有限梯形图触点、串并联、比较、边沿、普通/SET/RESET线圈和有限MOVE模型；
- ST、梯形图、规范化ST生成全部经过唯一IR；
- PLC窗口：ST编辑、错误行高亮、梯形图JSON、双向转换、变量监视和通信/扫描状态；
- PLC通信服务：输入映像映射、trace/box/方向校验、未Ready联锁、一次性机器人启动和一次性周期完成；
- PLC无界面运行；机器人/3D窗口的阶段2联调模拟；
- 高低箱真实TCP ZeroMQ集成测试和全部阶段1通信回归。

## 3. 实际测试结果

环境：Windows 11 x64、CPython 3.13.14，执行日期2026-07-17。

```text
pip check: PASS（No broken requirements found）
compileall: PASS
单元测试: 28/28 PASS，0 FAIL
集成测试: 6/6 PASS，0 FAIL
plc_app --check: PASS，phase=2
robot_app --check: PASS
visual_app --check: PASS
GUI冒烟: 3/3进程实际启动并优雅退出，退出码均为0
PLC无界面扫描1秒: PASS，退出码0
```

集成测试包含阶段1的任意启动顺序、心跳超时/重连、异常退出重启、无效JSON、重复消息和非阻塞发送，以及阶段2的真实ZeroMQ高箱后低箱两个周期。阶段2测试先确认机器人Done单独成立不会完成，再发送匹配目标到位并确认完成。

## 4. 复现命令

```powershell
cd D:\develop\Codex\CodexEKS\height-sort-sim
.\scripts\run_phase2_checks.ps1
.\scripts\start_all.ps1
```

单独启动：

```powershell
.\.venv\Scripts\python.exe -m plc_app
.\.venv\Scripts\python.exe -m robot_app
.\.venv\Scripts\python.exe -m visual_app
```

PLC无界面运行10秒：

```powershell
.\.venv\Scripts\python.exe -m plc_app --headless --duration 10
```

可复现GUI冒烟关闭：

```powershell
$env:HEIGHT_SORT_UI_SMOKE_MS='3500'
.\scripts\start_all.ps1
```

## 5. 新增文件

```text
plc_app/examples/height_sort.st
plc_app/plc/__init__.py
plc_app/plc/compiler.py
plc_app/plc/ladder.py
plc_app/plc/model.py
plc_app/plc/parser.py
plc_app/plc/runtime.py
plc_app/plc/st_generator.py
plc_app/headless.py
plc_app/service.py
plc_app/ui.py
tests/unit/test_plc_language.py
tests/unit/test_plc_service.py
tests/integration/test_plc_stage2.py
scripts/run_phase2_checks.ps1
docs/phase2-report.md
```

## 6. 修改文件

```text
plc_app/__main__.py
shared/runtime.py
shared/ui/communication_window.py
README.md
docs/architecture.md
docs/ladder-ir.md
docs/plc-language-subset.md
docs/testing.md
```

没有新增第三方依赖，因此本阶段未改变 `requirements.lock` 或许可证审计结论。

## 7. 尚未完成与边界

- 不是完整IEC 61131-3，只支持文档列出的有限子集；
- 梯形图是版本化模型和JSON编辑视图，不是商业级图形梯形图编辑器；
- Windows上的20 ms扫描是稳定调度目标，不是硬实时保证；
- 阶段2联调中，机器人在线心跳在未收到显式 `system.ready=false` 时作为Ready后备信号；阶段3将由真实机器人状态机发布Ready；
- 通信超时可使Ready变FALSE并阻止新启动，但全系统Fault锁存和三方人工复位联动留到故障闭环阶段；
- 机器人Busy/Done、目标到位和关节值均为联调模拟，不包含FK/IK、轨迹、碰撞、抓取或3D物理；
- 连续20周期、IK失败、碰撞、掉落和完整通信中断安全状态不属于阶段2验收，尚未完成。

阶段2到此停止，未进入阶段3。
