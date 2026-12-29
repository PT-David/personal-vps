# 智能节点工作台 · 修订 8.2 试用验收

[下载 Windows ZIP](https://raw.githubusercontent.com/PT-David/personal-vps/e9a5c6d82693b5ce48ecdb3d2aaef17a95745921/deployments/nat-home-egress/client/trials/Workbench-r8.2.zip)　[Windows 作业](https://github.com/PT-David/personal-vps/actions/runs/52603811703/job/162776281277)　[逐条接收记录](examples/r8.2/receivers.csv)　[工单 #23](https://github.com/PT-David/personal-vps/issues/23)　[修订 8 复审](https://github.com/PT-David/personal-vps/pull/21#issuecomment-8194987279)

**从首页进入**　点「检查 v2rayN 当前节点」，在右下角点「查看入口」。选中主入口、第二入口、独立 LAN 或原生 TUN，查看 GUI 预期、工作台生成版、活动 Custom 和运行文件。打开工作台或点本机检查都不会访问公网，无需开 TUN。

- **只给 IP 也能按可见域名分流。** 两个 mixed 入口都在收到同一数字地址后，按稍后到达的 TLS 域名选中了不同代理。关闭嗅探或没有可见域名时，测试请求去了默认代理。
- **仅路由关时仍能嗅探。** 在测试中，打开「仅路由」后接收端拿到原 IP，关闭后拿到可见域名。工作台保留原选择。
- **保护可能先命中时不发送比较请求。** 独立取样、本机主 mixed 比较、真实应用经 TUN 接管分别给出结论。本次没有启用真实网卡接管。

| 核对项 | 记录 |
|---|---|
| 起点 | [PR #24](https://github.com/PT-David/personal-vps/pull/24) 的 [efb73ce](https://github.com/PT-David/personal-vps/commit/efb73ce59fa97c8686b8d3cea890ff2fcee5e4c2)，已先单独交付 [修订 8.1](REVISION8.1.md)。本 PR 只提交后续增量 |
| 工作台与测试 | [4d2766c](https://github.com/PT-David/personal-vps/commit/4d2766cebb1487946e9319658b3b7e91945f5c8d) 入口核对与本地接收，[8525bd1](https://github.com/PT-David/personal-vps/commit/8525bd1f58148dca3d75c23a4ef52fcdae66f672) 端口预留及旧版对照，[e9edf70](https://github.com/PT-David/personal-vps/commit/e9edf707a0aa75bf126c2f7a6b962c6feceb86c9) 进程与保护命中，[d2b88b1](https://github.com/PT-David/personal-vps/commit/d2b88b1efcb8da9571423b20337d67d28c963ef0) 严格 DNS 和重载，[e9a5c6d](https://github.com/PT-David/personal-vps/commit/e9a5c6d82693b5ce48ecdb3d2aaef17a95745921) 独立项目、监听复查和官方客户端的三组设置 |
| 试用包对应提交 | [e9a5c6d82693b5ce48ecdb3d2aaef17a95745921](https://github.com/PT-David/personal-vps/commit/e9a5c6d82693b5ce48ecdb3d2aaef17a95745921) |
| 文件 | `Workbench-r8.2.zip`，900,031 字节，93 项，重新下载后逐字节比较、CRC 与源文件核对通过 |
| SHA-256 | `42875f7540b3016ba94b3fcda4a77b3c462796279878225eb88388770a820f70` |
| 运行条件 | Windows、带 Tk 的 Python 3.10+、v2rayN 7.25.6、Xray 26.10.10（701af60） |

## Windows 实际运行

[![首页的一条结论与查看入口](examples/r8.2/win-home.png)](examples/r8.2/win-home.png)

[![双入口与监听归属，选择第二入口展开四份依据](examples/r8.2/win-dual.png)](examples/r8.2/win-dual.png)

| GUI 已开，Custom 和运行文件缺少原生入口 | GUI 已关，文件仍保留原生入口 |
|---|---|
| [![缺少原生入口](examples/r8.2/win-mismatch.png)](examples/r8.2/win-mismatch.png) | [![仍有原生入口](examples/r8.2/win-reverse.png)](examples/r8.2/win-reverse.png) |

| 无 TUN，只有一行可比较 | 原生保护可能先命中，四行保留独立取样 |
|---|---|
| [![一行完成，另一行未发请求](examples/r8.2/win-partial.png)](examples/r8.2/win-partial.png) | [![四次独立取样，未发比较请求](examples/r8.2/win-protected.png)](examples/r8.2/win-protected.png) |

[![点出口可看原因和保护位置](examples/r8.2/win-reason.png)](examples/r8.2/win-reason.png)

上图全部来自 [Windows Server 2022 隔离作业](https://github.com/PT-David/personal-vps/actions/runs/52603811703/job/162776281277) 的 `workbench-r82-ui`，归档 SHA-256 为 `04c021317a43df424e14ef11d0237f419a4a76396789cd374cffa3cfb21a9bc6`。已验证归档摘要和 CRC，保留七张原图。名称、目的地和 IP 均为合成示例。下列三组证据分开记录。

1. [官方 WPF 与实际 Xray](native23.py) 使用新建便携目录，关闭系统代理变更、TUN 和 LAN。测试脚本把合成选择写到此目录，分别由官方程序加载嗅探关、嗅探开且仅路由开、嗅探开且仅路由关。检查主、第二入口的生成结果。随后载入 Custom，两个 TCP 监听均与主进程及创建时间匹配，未见同源前置进程。打开、点检查、看详情、复制脱敏报告和打开帮助均未触发回显请求。
2. 部分完成图在上述 Custom 上使用合成回显，独立取样 2 次，只比较 1 行。另一行前面有可能先直连的规则，实测 IP 留空。没有向回显网站发包。
3. 两种开关冲突、四行保护和原因图使用停止状态的合成文件。四行保护图模拟监听及回显。Windows Xray 只做 `run -test`，未创建、启动或接管 TUN。前置进程另用五组合成 Windows 进程表检查相对路径、绝对路径、相似文件名、普通配置和信息缺失。实际旧版前置 TUN 仍待验。

## A · 哪个入口能读域名

按 [7.25.6 创建入站](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayInboundService.cs#L13-L100) 和 [构建每个 mixed](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayInboundService.cs#L151-L181) 的顺序检查。每个 mixed 先各自创建。随后原生 TUN 复用主入口的嗅探对象，并设置仅路由开。

| GUI 与文件组合 | 主入口 | 第二入口、独立 LAN | 原生 TUN |
|---|---|---|---|
| 无原生 TUN | 跟随 GUI | 跟随 GUI | 无 |
| 原生 TUN，GUI 仅路由关 | 仅路由开 | 仅路由关 | 仅路由开 |
| 原生 TUN，GUI 仅路由开 | 仅路由开 | 仅路由开 | 仅路由开 |
| 主动关闭嗅探 | 关闭 | 已有的入口均关闭 | 已有的入口关闭 |

[实际 ZIP 对照](replay23.py) 分别从两个受摘要保护的包加载代码，在临时目录独立构造输入。组合包括共享与独立 LAN、可选第二端口、原生 TUN、嗅探、仅路由、FakeDNS 和三种协议。没有启动 LAN 或隧道。

| 输入 | 修订 8.1 | 修订 8.2 |
|---|---:|---:|
| 768 组符合官方继承关系的配置 | 误拒 64 | 误拒 0 |
| TUN 单独关嗅探、TUN 协议缺项、主入口仅元数据、第二入口域名排除、独立 LAN 的 IP 排除、数字冒充布尔值 | 误放 6 | 误放 0 |
| 分别缺少一条保护的 5 份异常样本和不支持的旧版前置核心 | 6 份均拒绝 | 6 份均拒绝 |
| 合成回显 `224.0.0.1` | 错误接受 | 拒绝 |

[入口专项](../client/test_inbound23.py) 还检查每个入口的开关、有效协议、排除项、仅元数据、仅路由、[FakeDNS 解析器与地址池](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayDnsService.cs#L128-L153)，以及缺少可分配域名时没有生成地址池的情形。旧精简配置两端都未声明嗅探时保留原文件，缺少依据显示「未核实」。不识别的入站不会被复制。

- GUI 切换原生 TUN 不会给已有 Custom 自动补入口。反向不一致同样提示。未用旧的 `configPre.json` 推断正在接管，也不重建、不提权、不切节点。
- 主监听消失、权限变化、地址族或进程身份变化、检查途中改文件时撤回旧判断。第二入口单独异常按该行展示。诊断不导出路径、进程号、命令行、规则内容、排除列表、地址、凭据或节点名。
- 早期 Windows 原生样本触发 [Xray Windows 专属的 DNS 校验](https://github.com/XTLS/Xray-core/blob/701af60/infra/conf/tun.go#L49-L65)。保留严格防漏和路由，按[官方模板](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Sample/SampleTunInbound)为隔离样本补上文档测试地址。有效文件通过 `-test`，只缺该 DNS 列表的内存负例得到退出码 23 和对应原因。工作台提前提示用户核对设置，无自动填入或降低防护。

## B · 只给 IP 时的接收结果

[逐条 CSV](examples/r8.2/receivers.csv) 记录入口、开关、请求地址类型和目标、实际收到的目标、接收端与直连计数。主、第二入口各 32 条，补充 12 条独立 LAN 标签的回环验证。每条结果来自 [隔离 Xray 及独立接收端](sniff23.py)。代理 A 为首个默认出口，精确域名 `choose-b.test` 走代理 B。`other-a.test` 和 `outer-only.test` 都没有对应的域名规则。域名策略为 `AsIs`。

1. 先做 SOCKS 直接提交域名的对照。数字组的 TCP 请求只含 `05 01 00 01 c0 00 02 57 01 bb`，即 `192.0.2.87` 的 443 端口。客户端等到 SOCKS 成功响应之后才发送 OpenSSL 生成的 TLS ClientHello。HTTP 用同一 IP 的 80 端口。UDP 使用 SOCKS5 UDP 数据报，地址字段同样是数字 IP。
2. 沿用工作台生成的入站、规则和出口顺序。隔离副本中各出口接至不同的不转发回环接收端，读取实际 SOCKS 地址类型和目标并逐字节核对载荷。ATYP 1 为 IPv4，3 为域名。另保留真实 blackhole 复测。正向分流以收包结果为准。
3. 表内每格依次给出接收端和最终目标。两入口的结果逐项一致。`IP` 均指上面的同一个文档测试地址。直连监测列合并主、第二入口的该组全部观测。

| 最初提交与后续内容 | 嗅探开，允许改写 | 嗅探开，仅路由 | 嗅探关 | 直连监测 |
|---|---|---|---|---:|
| SOCKS 域名，TLS 无 SNI | B，指定域名 | B，指定域名 | B，指定域名 | 0/6 |
| 数字 IP，TLS 带 `choose-b.test` | B，该域名 | B，IP | A，IP | 0/6 |
| 数字 IP，TLS 带 `other-a.test` | A，该域名 | A，IP | A，IP | 0/6 |
| 数字 IP，TLS 无 SNI | A，IP | A，IP | A，IP | 0/6 |
| 数字 IP，TLS 仅给外层名 | A，外层名 | A，IP | A，IP | 0/6 |
| 数字 IP，HTTP Host 为 B 域名 | B，该域名 | B，IP | A，IP | 0/6 |
| 数字 IP，QUIC 未列入嗅探 | A，IP | A，IP | A，IP | 0/6 |
| 数字 IP，QUIC 已列入嗅探 | B，该域名 | B，IP | A，IP | 0/6 |
| 指定直连的 `monitor.test` | 直连监测，域名 | 直连监测，域名 | 直连监测，域名 | 6/6 |

| 另测场景，两入口各一次 | 接收结果 | 直连监测 |
|---|---|---:|
| TCP 443 的 A 规则在 B 的精确域名规则前 | 两次均到 A，目标仍是 B 域名 | 0/2 |
| TLS 指定 `deny.test`，再测 UDP 443 在 B 之前阻断 | 监测版 4 次到 block，分别读到 deny 域名、B 域名 | 0/4 |
| 同样四次保留原始 blackhole | 所有接收端均无数据，4 条对应记录均指向 block | 0/4 |

**共 64 次。** A 收到 32 次、B 收到 18 次、指定直连 6 次、阻断监测 4 次、真实丢弃 4 次。其余 58 次未触发直连。附加独立 LAN 样本保留 `socks3` 的标签、嗅探和路由，仅将隔离副本的监听收窄到环回地址和临时端口。三组开关下测试 B 域名、A 域名、无 SNI、直连对照，分别与上表相同，直连对照 3/3，其他 0/9。没有向局域网开放代理入口。

在 Linux 用 `strace -f -yy` 另跟踪这两组测试和下节五条保护测试的子进程。按套接字核对，82 个 TCP 监听均绑定回环地址。有显式 IPv4 或 IPv6 地址的连接和发送均指向回环。另见 Xray 为 UDP 出站临时分配 15 个通配地址的动态端口，实际目的地全为映射的回环地址。该记录只覆盖这两份测试脚本，不能推断个人电脑的流量。

**限制**　仅外层名是模拟。没有构造真实 ECH，也不能从 IP 还原不可见网站。QUIC 使用 [aioquic 1.3.0 在内存生成](quic23.py) 的固定 1,200 字节 v1 Initial，两个平台读取[同一数据](initial23.b64)。只验证首包识别和分流，未完成上游握手、HTTP/3 会话或外部网站访问。代理 A 与直连监测是两个不同接收端。

## C · 为什么有独立对照仍不能比较

[两份独立项目](../client/test_inbound23.py) 从各自的入口设置生成并发布至一次性目录。每份均有双出口和四出口组合。取样与主 mixed 回显采用合成值，逐行记录调用，结束后复读文件。没有在带 TUN 的项目上删除或移动保护规则。

| 项目与出口数 | 独立取样 | 可比较 | 主 mixed 比较请求 | 判定 |
|---|---:|---:|---:|---|
| 无 TUN，2 | 2 | 2/2 | 2 | 两行一致 |
| 原生保护，2 | 2 | 0/2 | 0 | 未比较 |
| 无 TUN，4 | 4 | 4/4 | 4 | 四行一致 |
| 原生保护，4 | 4 | 0/4 | 0 | 未比较 |

对主 mixed 的 HTTPS 请求，按端口、网络或入口可以排除第 1、3、5 条。第 2 条使用目标 IP，第 4 条使用本机进程。单凭检测域名不能证明这两条一定无关。v2rayN 的[进程清单](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayRoutingService.cs#L238-L278)还可能包含其他核心。Xray [按运行时进程匹配](https://github.com/XTLS/Xray-core/blob/701af60/app/router/condition.go#L300-L395)，[Windows 查询](https://github.com/XTLS/Xray-core/blob/701af60/common/net/find_process_windows.go#L135-L169)依赖实际连接。确认主监听归属不能预先证明每个新连接的来源。

因此保留 [disjoint](../client/probes.py) 的准入条件。能证明确切去向的行照常比较。不能排除保护时，行内显示「保护优先，未请求」，详情显示 **「此模式无法确认去向，未发送本行比较请求」** 和规则序号。无安全行时不显示重排保护的入口，保留独立取样。不会报全部成功、线路故障或回退直连。

[五条保护命中实测](guards23.py) 使用两个独立本地 Xray，五条规则按原顺序全部保留，A、B、direct、block、dns 均为不转发的独立接收端。表中 `tun` 只是一个回环 mixed 的标签。IP 和端口都只用作封装目标，未向组播地址或 DNS 服务器发送网络包。

| 输入 | 实际接收端 | 直连监测 |
|---|---|---:|
| 普通测试进程，主入口 TCP 443，B 域名 | B | 0 |
| 第 1 条，UDP 5353 | block | 0 |
| 第 2 条，TCP 请求中只将 `224.0.0.1` 用作目标字段 | block | 0 |
| 第 3 条，另一 Xray 发送 B 域名到 53 | dns | 0 |
| 第 4 条，另一 Xray 发送与普通进程相同的 B 域名到 443 | direct 监测 | 1 |
| 第 5 条，`tun` 标签上的 B 域名到 53 | dns | 0 |

这是专门验证保护能够命中的隔离实验。工作台没有向被保护行发送比较请求。真实 HTTPS 回显还必须满足公网、IPv4、单一地址和非组播要求。独立对照和比较结果都拒绝组播，也不会显示组播 IP。回归包括同 IP、动态 IP、单行失败、30 分钟过期、误选、切换、配置变更、重载和来源变化。

## 兼容性与复跑

- [升级测试](upgrade19.py) 用修订 8 和 8.1 的实际 ZIP 建立三份绑定、两套未提交草稿。首次打开不写入。先后更新 A 的两份副本，B 的活动项、绑定、授权、草稿和撤销记录保持不变。只回退工作台不改外部副本。恢复完整备份后用旧版复开，文件逐字节一致。保留旧节点、共享规则、默认出口、手动协议切换和原存储格式。
- [HY2 重放](replay22.py) 的留空节点在修订 8、8.1、8.2 的草稿写入次数为 0、1、1。另核实 1,024 种核心和传输选项、三种身份冲突、5,632 种出口及默认值组合、144 组顺序、576 次单行遮挡修复和 240 种前置条件。离线 FAQ 浏览器检索 150 个词，无网络请求。
- Linux 从同一 ZIP 在 Python 3.13.5 / Tk 8.6.16 与 Python 3.10.22 / Tk 9.0.4 运行完整回归。两次各运行 292 项，290 项通过，2 项仅适用于 Windows 目录联接和 Win32 权限。 另有两种窗口环境的 12 次焦点回归。附加检查在四入口和四种目标协议下模拟 100%、125%、150% 缩放与小窗口滚动，活动窗口用 Esc 返回原控件。窗口已经失去焦点时不会强制抢回。这些是 Tk 模拟，不代表真实 Windows 高分屏结果。
- Windows 在一次性中文路径校验源文件、解压件和 `start.cmd --smoke`。包提交作业包含主、第二入口的 64 次实收。验收提交增加独立 LAN 标签的 12 次回环实收，未改变试用包。两次作业、完整套件和旧版回归可在本次 PR 中按提交和作业链接逐项核对。不同测试组有重叠，不相加计算通过率。

从 `deployments/nat-home-egress/client` 运行。Linux 需安装 Tk、中文字体、Xvfb、xauth，`P3_CORE` 指向已核对版本的 Xray。Windows 官方客户端交互只在[隔离 CI](../../../.github/workflows/p3d-windows.yml)中运行。不要指向个人目录。

```sh
scratch=$(mktemp -d)
python3 -B -X utf8 ../tests/bundle.py --extract-test "$scratch/试用"
python3 -I -B -X utf8 ../tests/replay23.py
python3 -B -X utf8 ../tests/sniff23.py
python3 -B -X utf8 ../tests/guards23.py
(cd "$scratch/试用" && xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' python3 -B -X utf8 -m unittest -v)
xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' python3 -B -X utf8 ../tests/upgrade19.py r8.1
python3 -I -B -X utf8 ../tests/matrix19.py trials/Workbench-r8.2.zip
python3 -I -B -X utf8 ../tests/matrix22.py trials/Workbench-r8.2.zip
```

## 升级、必要时回退与待验

1. 关闭旧工作台，保留旧程序。把整个 `%LOCALAPPDATA%\VPS-P3D2` 数据目录和 v2rayN 的自定义文件分别私密备份到目录外，避免上传或放进同步盘。可从修订 8 直接试用 8.2。
2. 用 `Get-FileHash .\Workbench-r8.2.zip -Algorithm SHA256` 对照本页摘要。完整解压到新目录，双击 `start.cmd`。不要同时运行两个版本。核对节点、组合、规则集、草稿和绑定。无需重新绑定或开启 TUN。
3. 只想确认入口时，点首页「检查 v2rayN 当前节点 → 查看入口」即可。不需要保存、更新、切换或重载。要回退时退出工作台，另存当前状态，用旧程序与对应的完整备份恢复。只有另外更新过外部副本时才需单独恢复对应文件并在 v2rayN 手动重载。
4. **仍需实机验证**　用户电脑安装路径、实际应用的可见域名、DNS 解析、真实 LAN 访问、旧版前置核心、网卡接管、公网出口、端口跳跃和整机防漏均未据此判定。无需为了本次验收改动个人系统。若后续必须验证接管，应在另行授权的一次性 Windows 环境先做快照，记录原代理、路由与 DNS。只用一个 TUN，保留五条保护，使用未配置代理的测试应用向受控站点发送一次数字 IP 加可见 SNI、一次无 SNI，核对网卡、实际接收端与直连监测。完成后恢复虚拟机快照并复核原状态。
5. 本次没有访问用户的真实客户端、VPS 或 PPM，没有更改系统网络，没有添加临时测试模式。保留第二阶段，待 Work 独立复审，不合并、不正式发版。
