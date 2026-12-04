# Windows 运行时和打包

## V0.2 发布方式

ZIP 包含 Rich 终端与 Flask、Waitress 本机管理所需的锁定 Python 依赖。
浏览器使用本地 HTML、CSS 和原生 JavaScript。运行时从 `app/vendor`
加载，许可证和分发元数据随各包提供。MarkupSafe 使用上游 wheel 内的
Python 后备实现。维护者可在联网的构建机执行
`python netlab/package_windows.py --fetch --wheels <wheel目录> --out <输出目录>`。
已缓存锁定 wheel 时省略 `--fetch` 可完全离线重建。程序首次和日常运行无需安装依赖。

服务监听自动选择的 IPv4 回环地址。浏览器使用当次启动链接建立会话，
随后 API 以会话 Cookie 和同来源令牌访问。本地状态文件放在便携数据目录。
新建连接和修改经 Host、Origin、请求体限制及认证校验，报告由库内记录定位。
快测和监测的主动传输使用同一跨进程锁。后台服务由 Start 开启，也可从设置停止。
Windows 不需要配置系统服务、管理员权限或网络访问规则。

schema 4 新增监测会话、采样与事件，迁移前自动制作一致性私人备份。被动采样
使用已有原生计数与真实独立窗口。运行环境变化会结束该段监测。

## V0.2-beta.1 入口、偏好与后台

显式 SOCKS5 与无认证 HTTP CONNECT 共用连接期限、证书和主机名校验、应用载荷预算、
取消和跨进程锁。CONNECT 响应头上限 16 KiB，隧道建立后才发送 HTTPS。
实际入口随运行或会话快照保存。旧记录按原 SOCKS5 口径查阅。

日常监测默认每 3 秒采集网卡、每 30 秒请求 16 KiB。短时采样占用会话内部预留，
与常规主动预算分账，遵循同一总额。两个主动任务不能同时占用探针。
异常、缺测、恢复和用户标记分别保存。整理过期原始样本先预览、备份并复核范围，
保留摘要和事件。

偏好保存在 schema 4 现有 `app_state`，有独立版本、字段限制与事务更新。
设置页可退出整个后台。可选空闲自动退出默认关闭，启用后结合近期可见页面活动、
认证请求和快测锁判断，并等待当前任务收尾。重开 Start 时可重新进入本机管理。

## V0.2-alpha.2 证据

数据库仍为 schema 4。新版请求可带阶段、可用计时、应答或系统码。旧记录缺这些
字段时显示未记录。显式 SOCKS5 测量继续使用原证书校验、固定目标与应用载荷预算。
实际目标 IP 版本未知时继续保留未知。

Windows 网关探测取 GetAdaptersAddresses、GetIfTable2 和 GetIpForwardTable
重合的活动物理 IPv4 默认网关。多路或证据不足时先留候选。只向已核实的目标
发送一次 ICMP。候选地址、接口名和监听进程证据仅在本机可见。脱敏包允许有限的
阶段代码、计时及网关选择状态。普通快测与监测使用同一选择规则。

## V0.1 历史实现

Beta.1 Windows ZIP 包含 Python 源码与启动脚本，验收平台为 Windows x64，使用 Windows Python 3.10+。包内没有 Python、curl、OpenSSL 或其他第三方二进制。Windows Python 的标准库 `ssl` 从系统加载信任证书，其 OpenSSL 版本、解释器路径和架构记录在本地报告中。PowerShell 和 Windows .NET 接口来自系统。已有 Rich 可选用，纯文本无需安装依赖。没有需要随包分发的第三方许可证文件。 [Python Windows 安装](https://docs.python.org/3/using/windows.html) · [Python SSL 默认信任库](https://docs.python.org/3/library/ssl.html#ssl.SSLContext.load_default_certs)

HTTPS 使用标准库 TLS 的证书及主机名校验，经显式无认证 SOCKS5 发送域名。默认不重试、不跟随重定向、关闭自动压缩。应用字节由有界 HTTP reader 计数，按每项上限预留预算，并为读取缓冲与 TLS 记录保留余量。四个默认请求共预留小于 4.2 MB，统一每线路 10 MB。应用吞吐用实收字节除以单调墙钟时间，包含本次连接、TLS 和 HTTP。RTT／丢包等协议专属指标留待有对应证据时测量。

维护者在仓库根目录执行 `python3 netlab/package_windows.py --out <输出目录>`。打包按固定清单和顺序写入 ZIP，并验证 CRC，另外生成 SHA-256 文件。包内包含两个日常入口、自检入口、简明使用说明、`app/` 和本说明。依赖与用户数据不进入包。

Windows 网卡计数、网关和 IPv4 SOCKS 监听 PID 来自系统 IP Helper API，在当前 Python 进程内通过有限后台调用读取。采集过程不启动 Python helper 或 PowerShell。起始计数最多等 1.75 秒。只有两次同来源采样完整覆盖 HTTPS 且计数有效时，才计算各接口的增量和平均速率。网卡计数含本机后台与封装流量。 [GetIfTable2](https://learn.microsoft.com/en-us/windows-hardware/drivers/network/getiftable2) · [MIB_IF_ROW2](https://learn.microsoft.com/en-us/windows-hardware/drivers/network/mib-if-row2) · [GetAdaptersAddresses](https://learn.microsoft.com/en-us/windows/win32/api/iphlpapi/nf-iphlpapi-getadaptersaddresses) · [GetExtendedTcpTable](https://learn.microsoft.com/en-us/windows/win32/api/iphlpapi/nf-iphlpapi-getextendedtcptable)

双击 `Self-Check.cmd` 可对比当前进程直接查询、空 Python 进程、串行与并行 helper，并记录启动、入口、DLL、API、解析和 IPC。自检只访问本机，生成脱敏 JSON 到 logs/。Windows CI 另外启用 `--compare-powershell`，以 Get-NetAdapterStatistics 与前后直接读取的计数作同窗口对照。

## Beta.1 数据结构与备份

设备、网络、线路、节点和有序节点 ID 存在每个不可变的配置快照里。SQLite schema 3 只增加档案启用状态、配置快照查询索引和逐请求样本 ID。目标记录原探针键，并在新样本记录固定 HTTPS 目标 URL。旧样本的缺失条件保留为未知。结束前异常退出的旧运行在历史里标识可能中断，保留已有样本和原状态。

迁移在一个 SQLite 写事务内完成。打开旧 schema 1／2 前使用 SQLite Backup API 制作独立一致性备份，并验证数据库完整性和外键。备份 ZIP 只包含私有数据库、该快照引用的报告和 SHA-256 清单。缺失报告记录在清单里。恢复逐项核对文件、清单与相对引用，验证后才把临时目录发布为独立新目录。 [SQLite Backup API](https://www.sqlite.org/backup.html)

Beta.1 继续使用 Python 标准库和 Windows 系统 API。备份 ZIP、SVG 与 SQLite 均可离线使用，现有可选 Rich 和外部工具无需安装。Windows CI 对 Python 3.10／3.13 x64 分别验证。ARM64 留待实测。

Windows IPv4 网关的单次 ICMP 探针使用 `IcmpSendEcho`。本地回环与失败状态先在 Windows CI 验证，再接入快测。网关探针有独立短期限，未应答不会改变 HTTPS 结果，也不表示业务丢包。入口 ICMP 的既有路径不变。 [Microsoft IcmpSendEcho](https://learn.microsoft.com/en-us/windows/win32/api/icmpapi/nf-icmpapi-icmpsendecho)

## Beta.2 终端与参考基线

终端层使用 Python 标准库、Windows 控制台 API 和 VT 控制码。VT 可用时刷新页面并用颜色辅助状态，旧控制台使用原生清屏，重定向输出按顺序保留文本。NO_COLOR 及 --plain 关闭颜色。中文宽度按 Unicode 字符计算，窄屏按列换行。无新增需下载、固定或随包分发的第三方依赖。

参考窗口为同一配置的最近 30 次历史运行。条件匹配后保留完整成功样本，排除部分、取消、失败和用户标记异常。路径核验不足时只给声明路径参考，字段未知或变化则显示原值。高位参考锚点为窗口内吞吐最高三项的中位，至少五项时展示。默认历史保持率参考阈值为 50% 和 80%，工具与设置可修改。旧 HTML 保留生成时依据，历史页可重算。异常标记和参考阈值使用现有 SQLite app_state，仍为 schema 3。

分享 ZIP 包含 CSV、JSON、必要的结构化本地证据和带 SHA-256 的口径清单，由显式允许字段生成。运行、样本、参考历史和网卡编号仅在包内有效。生成结果留在 exports/，用户自行决定是否分享。私人备份含原始数据，存于 backups/。
