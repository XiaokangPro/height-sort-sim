# 阶段4完成报告：3D生产线可视化程序

## 1. 完成结论

阶段4已完成并停止，未进入阶段5。`visual_app` 现在是独立的 pyglet/OpenGL 3D桌面程序，场景、机器人显示、基础物理、传感器和ZeroMQ桥接均已实际运行。

实现范围：

- 世界单位固定为米、千克、秒，右手坐标系 `+Z` 向上；
- 代码生成地面、输入输送线、左右目标台、四个传感器体积、高/低箱、七段机器人几何和双指夹爪；
- 固定 `1/120 s` 步长的重力、平台接触、输送带、释放速度继承和掉落检测；
- 接收六轴关节、TCP、夹爪和执行状态，更新机器人显示和安全刚性附着；
- 高度、装载、左目标和右目标空间传感器通过统一协议向PLC发送消息；
- 机器人连杆对场景AABB的基础离散碰撞检测，碰撞/掉落发布 `system.fault`；
- HUD显示连接、消息计数、trace、箱体、传感器、机器人、夹爪和故障；
- 高/低箱、暂停/继续、复位、碰撞注入和轨道摄像机控制；
- 无界面确定性循环与真实ZeroMQ集成测试。

## 2. 技术选择与边界

优先方案Panda3D加Bullet已在阶段0审计，但官方Windows wheel捆绑多种第三方二进制且未携带足以逐项确认的许可证清单，因此没有下载到项目或作为依赖使用。PyBullet当前没有满足本项目CPython 3.13/Windows锁定要求的官方wheel。

采用已审计并固定的 `pyglet==2.1.15`（BSD-3-Clause）做窗口、输入和OpenGL渲染；几何和固定步长物理由项目代码实现，未下载任何CAD、纹理、字体或媒体素材。本实现只覆盖A0确定场景，不等价于Bullet通用刚体求解器，也不宣称工业数字孪生精度。

## 3. 实际测试结果

环境：Windows 11 x64、CPython 3.13.14、项目 `.venv`、锁定依赖。

| 检查 | 结果 |
|---|---:|
| Python编译 | 通过 |
| 全量单元测试 | 44/44通过，其中阶段4场景5项 |
| 全量真实TCP集成测试 | 9/9通过，其中阶段4链路1项 |
| visual_app高低箱交替自动循环 | 20/20通过 |
| OpenGL真实窗口3秒冒烟与优雅退出 | 通过，退出码0 |

窗口冒烟最初发现 `pyglet 2.1.15` 的 `Label` 不接受 `bold` 参数，且初始化异常后网络线程会保持进程。最终实现移除了不兼容参数，并将网络启动延后到OpenGL/HUD资源成功创建后；窗口关闭统一停止网络线程。修复后重新运行通过。

## 4. 复现命令

```powershell
cd D:\develop\Codex\CodexEKS\height-sort-sim
.\scripts\run_phase4_checks.ps1
.\scripts\start_visual.ps1
```

分别复现：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests\unit -p "test_*.py" -v
.\.venv\Scripts\python.exe -m unittest discover -s tests\integration -p "test_*.py" -v
.\.venv\Scripts\python.exe -m visual_app --auto-test --cycles 20
$env:HEIGHT_SORT_UI_SMOKE_MS="3000"
.\.venv\Scripts\python.exe -m visual_app
Remove-Item Env:HEIGHT_SORT_UI_SMOKE_MS
```

## 5. 新增文件

- `config/scene.json`
- `visual_app/service.py`
- `visual_app/ui.py`
- `visual_app/simulation/__init__.py`
- `visual_app/simulation/config.py`
- `visual_app/simulation/geometry.py`
- `visual_app/simulation/scene.py`
- `tests/unit/test_visual_scene.py`
- `tests/integration/test_visual_stage4.py`
- `scripts/start_visual.ps1`
- `scripts/run_phase4_checks.ps1`
- `docs/phase4-report.md`

## 6. 修改文件

- `visual_app/__main__.py`：切换到阶段4 GUI、headless和auto-test入口；
- `robot_app/service.py`：接收场景安全故障并锁存机器人Fault；
- `README.md`：阶段4状态、运行命令和操作说明；
- `docs/architecture.md`：记录渲染/物理边界和技术决策；
- `docs/coordinate-system.md`：记录阶段4坐标与步长验证；
- `docs/testing.md`：记录阶段4回归门禁。

## 7. 尚未完成

- 三程序真实业务全闭环和高/低箱完整演示归入阶段5；
- robot Done与场景目标到位的全部故障矩阵、通信中断后人工复位、连续三进程20周期归入阶段5；
- 通用刚体旋转、摩擦、连续碰撞检测、任意复杂网格碰撞不属于A0阶段4实现；
- Windows打包、最终一键启停和第三方NOTICE归入阶段6。
