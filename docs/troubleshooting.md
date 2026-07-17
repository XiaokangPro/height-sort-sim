# Windows故障排查说明

## PowerShell阻止脚本

先解除当前交付目录文件的下载标记：

```powershell
Get-ChildItem -Recurse | Unblock-File
```

如组织策略仍禁止脚本，请联系管理员，不要永久关闭系统安全策略。

## 找不到或拒绝Python

安装脚本只接受CPython 3.13.14 x64。运行：

```powershell
C:\路径\python.exe -c "import platform,struct; print(platform.python_version(), struct.calcsize('P')*8)"
```

确认输出 `3.13.14 64`，然后使用 `Install.ps1 -PythonExe ...`。

## wheel安装失败

- 确认没有删除 `wheelhouse`；
- 检查 `requirements.lock` 与 `release-manifest.json` 哈希；
- 不要去掉 `--require-hashes`，也不要改成联网安装；
- 删除损坏交付目录，重新从已校验ZIP解压，而不是手工替换wheel。

## 端口被占用

```powershell
Get-NetTCPConnection -State Listen | Where-Object LocalPort -in 5555,5556,5557,5565,5566,5567
```

先运行 `Stop-All.ps1`。若端口属于其他程序，在 `config/endpoints.json` 中为六个端点选择未占用端口并同步所有电脑配置。

## 程序显示等待连接或超时

- 检查三个进程是否均已启动；
- 检查目标IP是否可达、防火墙是否允许TCP端口；
- 检查各电脑系统时间；
- 查看 `logs/messages/*.jsonl` 与窗口错误栏；
- 通信恢复后必须在3D窗口按 `R` 人工复位，Fault不会自动清除。

## 机器人窗口启动较慢

当前A0启动时重新计算关键位姿IK，本机约需7秒。等待机器人显示Ready；不要在初始化期间连续点击启动脚本。

## 3D窗口黑屏、闪退或帧率低

- 更新显卡驱动并确认支持OpenGL 3.3；
- 不要通过不支持硬件OpenGL的远程桌面运行；
- 恢复 `config/scene.json` 默认相机和物理步长；
- 运行 `scripts/Run-Performance.ps1` 检查 `visual-fps.json`；
- 查看控制台或日志中的shader/OpenGL错误。

## 箱体不动或机器人不抓取

- 检查3D场景是否因空格键暂停；
- 先按 `R` 复位，再等待Ready；
- 一轮未完成前不要再次按 `H`/`L`；
- 检查装载、高度和目标传感器状态；
- PLC必须处于RUNNING而非PAUSED。

## Stop-All提示没有进程，但窗口仍存在

这通常表示窗口由单独的 `Start-PLC/Robot/Visual.ps1` 启动。请正常关闭窗口；一键停止只跟踪 `Start-All.ps1` 创建的进程。不要使用按名称批量终止Python的命令。

## 配置无效

配置解析不会吞掉异常。错误会指出缺失字段、非法单位、无效关节或JSON位置。恢复交付包中的原始JSON，再逐项修改。IP、端口和路径不要写入Python源码。
