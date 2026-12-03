# Alpha.3 运行时和打包

Windows ZIP 为架构无关的 Python 源码与启动脚本，对 x64 和 ARM64 使用对应的 Windows Python 3.10+。包内没有 Python、curl、OpenSSL 或其他第三方二进制。Windows Python 的标准库 `ssl` 从系统加载信任证书，其 OpenSSL 版本、解释器路径和架构记录在本地报告中。PowerShell 和 Windows .NET 接口来自系统。已有 Rich 可选用，纯文本无需安装依赖。没有需要随包分发的第三方许可证文件。 [Python Windows 安装](https://docs.python.org/3/using/windows.html) · [Python SSL 默认信任库](https://docs.python.org/3/library/ssl.html#ssl.SSLContext.load_default_certs)

HTTPS 使用标准库 TLS 的证书及主机名校验，经显式无认证 SOCKS5 发送域名。默认不重试、不跟随重定向、关闭自动压缩。应用字节由有界 HTTP reader 计数，按每项上限预留预算，并为读取缓冲与 TLS 记录保留余量。四个默认请求共预留小于 4.2 MB，统一每线路 10 MB。应用吞吐用实收字节除以单调墙钟时间，包含本次连接、TLS 和 HTTP。RTT／丢包等协议专属指标留待有对应证据时测量。

维护者在仓库根目录执行 `python3 netlab/package_windows.py --out <输出目录>`。打包按固定清单和顺序写入 ZIP，并验证 CRC，另外生成 SHA-256 文件。包里只有两个入口、简明使用说明、`app/` 和本说明。依赖与用户数据不进入包。

Windows 网卡计数、网关和 IPv4 SOCKS 监听 PID 来自系统 IP Helper API，分别通过 Python 子进程调用。主快测无需启动 PowerShell。起始计数最多等 1.75 秒。只有两次同来源采样完整覆盖 HTTPS 且计数有效时，才计算各接口的增量和平均速率。网卡计数含本机后台与封装流量。 [GetIfTable2](https://learn.microsoft.com/en-us/windows-hardware/drivers/network/getiftable2) · [MIB_IF_ROW2](https://learn.microsoft.com/en-us/windows-hardware/drivers/network/mib-if-row2) · [GetAdaptersAddresses](https://learn.microsoft.com/en-us/windows/win32/api/iphlpapi/nf-iphlpapi-getadaptersaddresses) · [GetExtendedTcpTable](https://learn.microsoft.com/en-us/windows/win32/api/iphlpapi/nf-iphlpapi-getextendedtcptable)

维护者可运行 `python netlab/netlab.py --plain --compare-powershell self-check`，同时记录原生查询和旧 PowerShell 启动／子项用时。菜单自检默认只测原生方法。两者只访问本机，文件留在 logs/。
