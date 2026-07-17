# Tools

- `verify_wheels.ps1`：在唯一的系统临时目录中重新下载锁定 wheel，强制校验 SHA-256，完成后安全清理临时目录。
- `message_replay.py inspect <log>`：重新校验JSONL记录中的全部有效信封和payload。
- `message_replay.py replay <log> --renew-ids`：按记录顺序把outbound REQ命令发送到当前配置的实时端点；PUB状态只做离线检查，避免伪装在线生产进程。
