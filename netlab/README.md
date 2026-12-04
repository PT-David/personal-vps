# VPS NetLab

当前版本为 `0.2.0-beta.1.1`，面向配有 Python 3.10 或更高版本的 Windows x64 电脑。 [Windows ZIP](https://raw.githubusercontent.com/PT-David/personal-vps/netlab-v0.2.0-beta.1.1-windows/netlab/dist/VPS-NetLab-0.2.0-beta.1.1-windows-x64.zip) · [升级及日常操作](docs/Windows-README.txt)

- **Start.cmd** 在默认浏览器打开本机管理。可编辑完整档案、查历史和启动监测。使用 `Start.cmd --cli` 进入命令行管理。
- **Quick.cmd** 即时检测当前启用档案。结果可看应用下载、首字节响应、本地网关、代理可达和历史参考，并可展开逐请求证据。
- **监测** 支持 1 分钟、5 分钟或自定持续时长。网卡、轻量 HTTPS 和异常事件可在同一时间轴回看。可从预留预算内开启短时密集采样。
- **设置** 支持四档字号、常用默认值、后台状态和可选空闲退出。
- **本地存储** 支持私人备份、独立恢复目录和快测脱敏导出。关闭标签页后可再次打开当前会话。停止监测或本地服务从网页操作。

快测和监测可用显式 SOCKS5 或 HTTP CONNECT，默认 SOCKS5。历史参考区分实际方法，TUN 与接入网络仍按当次声明记录。 [运行时与打包](docs/runtime.md) · [开发回报](results/V0.2-beta.1.md)
