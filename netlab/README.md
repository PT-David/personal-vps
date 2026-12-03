# VPS NetLab V0.1 · Windows 日常快测

当前版本 `0.1.0-alpha.4`。在 Windows 本地经已选好的 SOCKS 路径测量，保存离线 HTML、SQLite 历史和运行诊断。下载安装请使用 [独立 Windows 试用包](https://raw.githubusercontent.com/PT-David/personal-vps/netlab-v0.1.0-alpha.4-windows/netlab/dist/VPS-NetLab-0.1.0-alpha.4-windows-x64-arm64.zip)。使用说明随包附带。 [Windows 使用说明](docs/Windows-README.txt)

## 使用和数据

- 准备 Python 3.10+，已有 venv 可复用。解压到可写目录，双击 `Start.cmd` 建档，之后双击 `Quick.cmd` 快测。菜单可选当前档案、打开最新报告和文件目录。
- 源码可用 `python netlab/netlab.py --data-dir <可写目录> --plain quick` 启动。安装包默认数据位于包根目录，`reports/` 是离线 HTML，`data/` 存 SQLite 和私有档案，`logs/` 存运行诊断。整目录可移动。升级只覆盖程序文件。
- 通过菜单 **7 导入 alpha.1** 可迁移旧库和报告。默认来源是 `%LOCALAPPDATA%\VPS-NetLab`。先在全新目录操作，导入保留旧库、旧配置快照和相对报告链接。HTML 和日志包含本机信息。
- `python netlab/netlab.py curl-info` 可单独检查旧版本使用的系统 curl。alpha.2 快测使用 Python 标准库 HTTPS。

## 探针和证据

档案提供 VLESS、Hysteria 2、AnyTLS 和其他／未知。探针根据明确选择的底层传输分派。TCP 型入口可测 TCP 建连，QUIC／UDP 入口在缺乏应答证据时显示未测。用户单独授权后才探测入口。相同 HTTPS 目标用于跨线路比较，节点和协议会话的核验结果保持未知。

快测使用固定出口观察、16／32 KiB 小对象以及 4 MB／12 秒限量下载，默认每线应用层预算 10 MB。原生 Windows 采样按接口分别展示，起始计数不可用时继续 HTTPS 并标明网卡未测。如需取证，双击 `Self-Check.cmd` 一次即可生成仅含脱敏计时和计数统计的报告。诊断基线、完整历史筛选、备份恢复、脱敏导出仍在原 V0.1 后续范围内。 [运行时与打包](docs/runtime.md) · [开发回报](results/V0.1.md)
