# VPS NetLab

当前版本为 `0.2.0-beta.1.3`，适用于 Windows x64 和 Python 3.10 以上。 [Windows ZIP](https://raw.githubusercontent.com/PT-David/personal-vps/netlab-v0.2.0-beta.1.3-windows/netlab/dist/VPS-NetLab-0.2.0-beta.1.3-windows-x64.zip) · [升级及日常操作](docs/Windows-README.txt)

- **Start.cmd** 在默认浏览器打开本机管理。可编辑完整档案、查历史和启动监测。使用 `Start.cmd --cli` 进入命令行管理。
- **Quick.cmd** 即时检测当前启用档案。结果可看应用下载、首字节响应、本地网关、代理可达和历史参考，并可展开逐请求证据。
- **检测条件** 在顶部统一管理。按线路保存入口，临时对照可显式恢复，重测可核对并使用上次快照。
- **监测** 推荐 10、20 或 30 分钟预设。图内框选，拖动时间轴平移，可单独取消选段或关闭固定读数。结束后生成完整离线报告。
- **设置** 支持字号、常用默认值、离开管理页面后自动退出和本地数据占用明细。
- **本地存储** 支持私人备份、独立恢复目录和快测脱敏导出。关闭标签页后可再次打开当前会话。停止监测或本地服务从网页操作。

快测和监测可用显式 SOCKS5 或 HTTP CONNECT，默认 SOCKS5。历史参考区分实际方法，TUN 与接入网络仍按当次声明记录。 [运行时与打包](docs/runtime.md) · [开发回报](results/V0.2-beta.1.3.md)
