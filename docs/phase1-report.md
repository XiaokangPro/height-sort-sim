# 阶段1完成报告：共享协议与ZeroMQ通信

完成日期：2026-07-17。环境：Windows 11 x64、CPython 3.13.14、pyzmq 27.1.0、libzmq 4.3.5。

## 完成内容

- 统一不可变消息信封、线程安全工厂和17类严格payload JSON Schema；
- `message_id`、周期/会话 `trace_id`、进程序列和Unix毫秒时间戳；
- 每应用独立REP命令端点、PUB状态端点、REQ客户端和SUB客户端；
- 命令ACK、同ID有限重试、持久化LRU去重、无效帧NACK；
- 500 ms心跳、2000 ms超时、进程session识别和自动重连；
- 网络工作线程、有界队列、Tk `after()` 非阻塞事件消费；
- PLC、机器人、3D程序三个独立通信状态窗口；
- PLC程序号1、机器人ACK、模拟六轴关节状态、模拟高度传感器；
- JSONL有效/无效消息记录、离线检查和实时REQ命令回放；
- 无界面模式、Windows一键启动和全量检查脚本。

## 最终测试结果

执行命令：

```powershell
.\scripts\run_phase1_checks.ps1
```

结果：

- `pip check`：通过，无损坏依赖；
- `compileall`：通过；
- 单元测试：11/11通过；
- 真实TCP ZeroMQ集成测试：5/5通过；
- 三应用 `--check`：3/3通过；
- 三窗口实际启动冒烟：3/3进程运行5秒未异常退出；
- 冒烟消息记录Schema复验：PLC 72、机器人70、3D程序67条，全部有效；
- 失败项目：0。

集成测试覆盖任意启动顺序、REQ/REP ACK、PUB/SUB状态、传感器、无效JSON、运行期重复、接收端重启后重复、三个应用逐一重启、机器人子进程强制终止/重启和对离线目标的非阻塞发送。

## 新增文件

- `shared/protocol/model.py`
- `shared/protocol/validation.py`
- `shared/protocol/recording.py`
- `shared/protocol/schemas/payloads.schema.json`
- `shared/communication/__init__.py`
- `shared/communication/node.py`
- `shared/ui/__init__.py`
- `shared/ui/communication_window.py`
- `shared/headless.py`
- `tools/__init__.py`
- `tools/message_replay.py`
- `scripts/start_all.ps1`
- `scripts/run_phase1_checks.ps1`
- `tests/unit/test_protocol.py`
- `tests/integration/test_communication.py`
- `docs/phase1-report.md`

## 修改文件

- `README.md`
- `config/endpoints.json`
- `docs/architecture.md`
- `docs/protocol.md`
- `docs/testing.md`
- `shared/protocol/__init__.py`
- `shared/protocol/schemas/envelope.schema.json`
- `shared/runtime.py`
- `plc_app/__main__.py`
- `robot_app/__main__.py`
- `visual_app/__main__.py`
- `tests/unit/test_phase0_skeleton.py`
- `tests/integration/README.md`
- `tools/README.md`

## 未完成内容

本阶段没有实现ST/SCL、梯形图、PLC扫描执行器、机器人FK/IK、轨迹执行、碰撞、真实关节模型或3D生产线。窗口中的关节和传感器均为阶段1通信模拟数据。PUB状态回放目前只支持离线检查；实时回放只发送日志中的REQ命令，以免伪装生产进程占用其PUB端口。

