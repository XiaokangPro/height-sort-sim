# ZeroMQ 与 JSON 协议 1.0

## 1. 信封

统一信封 Schema 位于 `shared/protocol/schemas/envelope.schema.json`。编码固定为 UTF-8 JSON，不允许 NaN、Infinity 或额外顶层字段。`message_id` 每条逻辑消息唯一；命令重试必须复用原 ID。`trace_id` 在一次分拣周期内不变；非周期心跳使用进程启动时生成的 session UUID。

`timestamp_ms` 是 UTC Unix epoch 毫秒；`sequence` 是每个发送进程每次启动后从0递增的无符号整数。安全超时使用本地单调时钟，不使用跨机器 wall clock。

## 2. 端点

每个应用各绑定一个命令 REP 端点和一个状态 PUB 端点，地址见 `config/endpoints.json`。客户端只连接配置地址。跨电脑部署时将 `127.0.0.1` 改为服务器网卡地址，并由防火墙显式开放六个端口。

- visual -> PLC：高度、装载、目标等需要确认的传感器事件；
- PLC -> robot：启动、急停、暂停、继续、复位；
- PLC/robot -> visual：需要确认的控制命令；
- PUB/SUB：心跳、Ready/Fault、关节/TCP/夹爪/执行状态和 PLC 监视状态。

命令请求必须获得 `robot.command_ack` 或通用确认 payload。超时重试使用同一个 `message_id`；服务端把固定大小LRU命令ID持久化到 `logs/dedup/`。即使接收进程在执行后、ACK前退出，重启后也只返回 `duplicate=true` 的ACK，不再次向应用投递。

## 3. 消息目录

| type | 主要发送方 | 关键 payload |
|---|---|---|
| `system.heartbeat` | all | session_id、uptime_ms、local_state |
| `system.ready` | all | ready、reason |
| `system.fault` | all | code、message、recoverable |
| `system.reset` | operator/PLC | reason |
| `system.command_ack` | all | command_message_id、accepted、reason、duplicate |
| `scene.spawn_box` | visual | box_id、height_class、dimensions_m、mass_kg |
| `sensor.height_detected` | visual | box_id、height_m、is_high |
| `sensor.loading_complete` | visual | box_id、complete |
| `sensor.target_reached` | visual | box_id、target、reached |
| `plc.sort_decision` | PLC | program_number、direction |
| `robot.start` | PLC | program_number |
| `robot.command_ack` | robot | command_message_id、accepted、reason |
| `robot.joint_state` | robot | position_rad[6]、velocity_rad_s[6] |
| `robot.tcp_state` | robot | position_m[3]、quaternion_xyzw[4] |
| `robot.gripper_state` | robot | state、width_m、attached_box_id |
| `robot.execution_state` | robot | state、program_number、done、fault_code |
| `cycle.complete` | PLC | box_id、direction、completed |

全部17类消息都在 `payloads.schema.json` 中拥有严格payload Schema。接收顺序固定为UTF-8/JSON解析、信封Schema、payload Schema；任何失败都拒绝投递并记录原始帧和错误。

## 4. 心跳、顺序和恢复

心跳默认500 ms，连续2000 ms未收到必要对端心跳即超时。活动周期超时进入锁存 Fault；空闲期超时进入 Not Ready。状态序列缺口要记录，但状态 PUB 不重传；关键事实由发送方周期重发，接收方按 trace/box 锁存。

阶段1通信恢复后心跳会自动回到在线；未来活动业务周期的Fault仍不得自动清除。进程重启通过新的 `process_session_id` 识别，并重置该对端的状态序列观察值。

## 5. 主题与线程规则

PUB multipart 第一帧为 ASCII 主题（例如 `robot.joint_state`），第二帧为信封 JSON。SUB 只订阅需要的前缀。网络线程使用 `zmq.Poller` 和有限轮询间隔；关闭时通过进程内事件退出，socket 设置有限 LINGER 后关闭。socket 不跨线程共享。

## 6. 记录与回放

每个网络线程写一个带进程session ID的JSONL文件。记录包含方向、传输方式、记录时间、有效标记和完整信封；无效帧以Base64保存。`tools.message_replay inspect`离线重验Schema，`replay`只向实时命令端点重放日志中的outbound REQ。PUB状态可离线检查，但阶段1不向生产PUB端口伪装原进程重放。
