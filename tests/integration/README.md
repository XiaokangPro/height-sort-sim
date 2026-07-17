# Integration tests

本目录包含真实TCP ZeroMQ测试，使用动态端口和实际工作线程/子进程，不使用网络mock。运行：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests\integration -v
```
