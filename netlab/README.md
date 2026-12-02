# VPS NetLab V0.1 · Windows 日常快测

阶段一版本 `0.1.0-alpha.1`。在 Windows 本地测量已选好的 SOCKS 线路，自动保存离线 HTML 和逐请求历史。

## 开始使用

1. 安装 Python 3.10 或更新版本，已有 venv 也可用。选择安装器的当前用户安装即可。阶段一没有必须安装的 Python 第三方依赖。环境已有 Rich 时可直接使用。
2. 在命令提示符运行 `curl.exe --version`，确认 curl 为 8.4 或更新版本。系统版本较旧时可选用 curl 官方 Windows 发行版，使其目录在当前用户的 PATH 中优先于系统旧版。 [Python Windows 文档](https://docs.python.org/3/using/windows.html) · [curl Windows 发行版](https://curl.se/windows/)
3. 启动已有代理客户端并选好线路，例如 CS。双击 `Start.cmd`，回车选快测。首次输入线路名称和本地 SOCKS 端口，协议和入口可留空。TUN 填当前状态，无法确认时保留未知。入口 IP 和 TCP 端口只在你希望直接探测该入口时填写。
4. 后续双击 `Quick.cmd` 复用档案。已手动换节点、端口或 TUN 状态时，可先在 `Start.cmd` 选择 **2 编辑档案**。选择 **3 打开最新报告** 或 **4 打开数据目录**。运行中可按 Ctrl+C 结束并保存已取得的数据。

文件放在 `%LOCALAPPDATA%\VPS-NetLab`，报告按 `reports/quick/日期/运行ID.html` 保存。断网时可照常打开。HTML 和数据库含本机测量信息，当前阶段应留在本地。

需要纯文本时，可在本目录运行 `py -3 netlab.py --plain quick`。

## 测量口径

快测使用显式 SOCKS，外部目标为固定 Cloudflare HTTPS 出口观察和小对象，限量下载沿用 R07B 的 4,000,000 B／12 秒口径。两个小对象用来比较响应时间，使用同一服务。每条线路的应用层预算为 10,000,000 B。后台与封装流量包含在网卡窗口内，各网卡分别显示。

报告区分档案声明与观察结果。SOCKS 端口和出口可以观测，实际节点身份显示为未知。外部直连未启用。限量下载展示本次应用吞吐，线路容量为未测。默认配置快照与逐请求结果都保存在 SQLite。阶段一历史给出同一配置的上次报告链接。

后续检查点包括多线路管理、诊断基线、备份恢复、脱敏导出和正式验收。见 [开发记录](results/V0.1.md)。
