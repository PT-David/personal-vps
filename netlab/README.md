# VPS NetLab

当前版本为 `0.2.0-alpha.2`，面向配有 Python 3.10 或更高版本的 Windows x64 电脑。 [Windows ZIP](https://raw.githubusercontent.com/PT-David/personal-vps/netlab-v0.2.0-alpha.2-windows/netlab/dist/VPS-NetLab-0.2.0-alpha.2-windows-x64.zip) · [升级及日常操作](docs/Windows-README.txt)

- **Start.cmd** 在默认浏览器打开本机管理。可编辑完整档案、查历史和启动监测。使用 `Start.cmd --cli` 进入命令行管理。
- **Quick.cmd** 即时检测当前启用档案。结果可看应用下载、首字节响应、本地网关、代理可达和历史参考，并可展开逐请求证据。
- **监测** 支持 1 分钟、5 分钟或自定持续时长。常规网卡统计与轻量 HTTPS 在同一时间轴记录，达到应用载荷预算后继续被动观测。
- **本地存储** 支持私人备份、独立恢复目录和快测脱敏导出。关闭标签页后可再次打开当前会话。停止监测或本地服务从网页操作。

使用已有的显式 SOCKS5 路径，TUN 与接入网络按当次声明记录。应用吞吐、网卡全部流量和探针失败分别显示。 [运行时与打包](docs/runtime.md) · [开发回报](results/V0.2-alpha.2.md)
