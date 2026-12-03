VPS NetLab 0.1.0-alpha.4 · Windows 日常快测

1. 把 ZIP 完整解压到可写目录，中文、空格和非 C 盘均可。不要从 ZIP 预览器直接运行。
2. 需要 Python 3.10 或更新的 Windows 版。已有 Python 或 venv 可直接复用，无需安装 curl 或 Python 包。
   从 https://www.python.org/downloads/windows/ 选择 x64 或 ARM64 的当前用户安装。
   也可把已有 venv 放到此目录的 .venv，或从已激活 venv 的命令行调用 Start.cmd。
3. 在现有代理客户端选好想测的线路。首次双击 Start.cmd，选 1 快测，选择协议并填写 SOCKS 端口。
   入口可以留空。TUN 不确定时保持未知。以后双击 Quick.cmd，使用最近选中的档案。
4. 双击 Start.cmd，选 3 打开最新报告或选 4 打开数据目录。断网也能看报告。
   切换代理节点由你操作，然后选 5 选择对应的已保存档案。选 6 可新建档案。

数据保存在解压目录。reports/ 是离线 HTML，data/ 保存 SQLite 和私有档案，logs/ 保存运行诊断。
移动时复制整个目录。升级时在关闭 NetLab 后覆盖 Start.cmd、Quick.cmd、Self-Check.cmd、README.txt、app/ 和 docs/，
保留 reports/、data/、logs/ 和其他私有目录。

已有 alpha.1 数据时，请在新解压目录的 Start.cmd 选 7 导入，来源默认为
%LOCALAPPDATA%\VPS-NetLab。导入后原文件仍可用，已有新档案或历史的目录会拒绝导入。
报告和日志可能包含本地信息，转发前请先核对内容。

本次快测经显式本地 SOCKS5 连接，不会自动切节点。4 MB 下载是本次应用体验测量。
节点、协议会话与线路最大容量需要独立证据。

如果网卡采集仍失败，只需双击一次 Self-Check.cmd。它不访问网络，自动在 logs/ 生成可分享的自检 JSON，其中不包含接口名、地址、进程号、文件路径或档案。
