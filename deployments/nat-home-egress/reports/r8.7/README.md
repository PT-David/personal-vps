# 工作台 8.7 · 固定 HY2 与单核心切换

**普通版能按网站分流。未交给代理的应用仍可能直连。** 在 Windows 原版 v2rayN 中，客户端 A 指定本机代理后，`a.example.org`、`b.example.org`、`c.example.org` 的请求分别送达 JP、US、TW。客户端 B 不使用代理，直接到达旁路接收端。客户端 C 读取当前用户的静态系统代理设置，因手动代理与 PAC 均未启用，也到了旁路。JP、US、TW 是三个隔离接收端的标签。

**原生 TUN 仍为实验功能**。本次没有创建网卡或改动系统网络。日用机继续用普通版。缺少获授权的可恢复 Windows 10 x64 实验机、独立控制台、快照及外部超时恢复、非回环双栈受控目标以及 DNS 和旁路观测。下一轮按[实机步骤与回退方案](LAB.md)先验一个固定 HY2 组合，不要求用户先升级、安装虚拟机或另购线路。

[下载 Windows 试用包](https://raw.githubusercontent.com/PT-David/personal-vps/e6ce80060f7ee0b0448525827b6662c765e710d3/deployments/nat-home-egress/client/trials/Workbench-r8.7.zip) · [复现与逐项范围](REPRODUCE.md) · [Windows 收包记录](fixed36/windows.json) · [同机性能](INTERACTION.md) · [本目录摘要](SHA256SUMS)

`Workbench-r8.7.zip`　118 项，1,012,022 字节。已从 GitHub 重新下载，核对整包、CRC 和每个文件。
SHA-256　`216be72a3bdf5a9998c7e8e088bfd71aedb8c29a3435c528c721cde831af0000`

## 用已有普通组合检查切换

1. 保持 TUN 关闭。确认 v2rayN 已加载固定 HY2 普通组合。如刚切换，先重启服务。在工作台首页点「检查 v2rayN 当前节点」→「组合详情」→「切换检查」。可记录普通基线再复查，关闭工作台后基线消失。无需额外节点、前置端口或更改 v2rayN 路由集。
2. 需要分流的应用使用现有本机代理。代理请求是否带域名、可见 TLS 名称、HTTP Host 或其他条件会影响命中。只有进入核心且未命中规则才用默认出口。系统代理、PAC、例外和应用自带代理的决策可能不同。
3. 需要独立取样时，先重载普通版，确认 TUN 已关，再从托盘退出 v2rayN。点「设置与诊断 → 可选出口验证 → 联网建立对照」。取样前后会检查进程和端口，中途可取消。完成后重开客户端，重载普通版并重新核对。平时只检查当前节点或切换状态，不用退出，也不发测试流量。

**在获准的隔离机切换**时，开关已开但普通文件仍在运行，首页显示「普通版未接管」。暂停请求，按自己正在做的动作看「准备进入」或「准备退出」。未配对、副本待写、监听归属不明或系统状态异常时先处理提示。开关已关但文件仍有原生入口时，回普通版并重载，复查网卡、路由和 DNS。[进入与返回顺序](../../client/TUN.md)

## Windows 实际运行

[托管作业](https://github.com/PT-David/personal-vps/actions/runs/53103781879/job/164442339468) · [固定 HY2 首页](fixed36/01-hy2-home.png) · [三个普通组合均未配对](fixed36/02-unpaired.png) · [普通基线](fixed36/03-baseline.png) · [取样被拦截](fixed36/04-sampling-stopped.png) · [配对但未启用](fixed36/05-paired.png)

Windows Server 2022（20348），v2rayN 7.25.6 x64，Xray 26.10.10，三个 Hysteria 2.14.0 服务。使用合成节点和回环目标。A、B、C 是同一隔离程序中的三种请求方式，未测试真实浏览器。作业进程具有管理员权限，没有启动原生配置或请求提权。工作台真实窗口与 WPF 客户端在同一隔离桌面运行。

| 实测项 | 本轮观察 |
| --- | --- |
| 普通版网站分流 | 直接给域名和同一 IP 加可见 TLS 名称，均按 a → JP、b → US、c → TW。IPv4 与 IPv6 的 HTTP Host b 到 US，纯 IP 无名到 TW。入口限定在主入口到 TW，在第二入口到 US |
| UDP 与拒绝 | 双栈 UDP 正对照都到 TW，UDP 443 在各自 1.2 秒观察窗内三路及旁路均未收到。JP 拒绝后没有在其他出口或旁路看到同一请求 |
| [只写普通副本](fixed36/06-pending.png) | 共享规则把 a 改到 US，只授权普通 HY2。其余副本未改，TUN 版[提示待写](fixed36/07-stale.png)。四项绑定保留 |
| [重载失败](fixed36/09-reload-denied.png) | 只在临时目录独占打开要复制的普通副本。原客户端重载时失去运行文件，旧实例仍持有两个监听，原连接仍可往返 JP。工作台拦住切换和记录基线。此阶段未发送新的业务请求 |
| 重载及回退 | 解除占用后重载，旧连接关闭。新连接到 US，恢复原规则并重载后新连接回 JP。两次重载均先停旧实例再启动新实例，间隔分别为 204.564 和 210.248 ms。原副本字节复原 |
| [退出再打开](fixed36/08-ordinary-reopened.png) | 原客户端两次均从托盘正常退出。另行中断隔离进程树后重启，原组合重新收到 JP 回执。三次结束后的 8 组系统数据与启动前未见差异，未留客户端、核心或代理监听 |
| 取样保护 | 未配对和有配对时均挡住并行取样。客户端退出后，实际临时 Xray 在成功、取消、取样父进程骤停三种情况下均回收并释放端口。正常路径通过界面逐条启动了三个不同的临时实例。回显站调用由本机断言替代。删除最后一个派生项、权限拒绝和外部重开由回归用例覆盖 |

**下面只验证提示。** 这些截图来自同一 Windows 作业的真实控件，开关、网卡、路由或权限状态使用合成输入，不作为接管或系统恢复证据。

[三个普通组合的首页](fixed36/fixture-three-home.png) · [无配对时的两个方向](fixed36/fixture-three-middle.png) · [已配对首页](fixed36/fixture-bound-home.png) · [有配对时的两个方向](fixed36/fixture-bound-middle.png) · [开关已关仍有入口](fixed36/fixture-off-native.png) · [局部覆盖](fixed36/fixture-partial.png) · [权限不明](fixed36/fixture-permission.png)

## 回归与交接

- Windows 从上述 ZIP 解包执行的 [393 项测试](regression.csv)全部通过，Linux 在 Python 3.12 和 3.13 下各通过 391 项，均跳过目录联接和 Win32 查询两项 Windows 专项。另有 [Linux 普通协议回执](linux.json)。
- 从 8.4.1、8.5、8.6 的三个独立合成项目升级，Windows 和 Linux 均保留 3 处绑定及 2 份草稿，能用原程序重新打开逐字节还原的旧备份。[Linux 共验十个旧版](upgrades-linux.txt)，含 6.1 双出口及修订 7 到 8.4，另验 [8.4 已绑定配对](paired-upgrade-linux.txt)和 [20 组保存隔离](save30-linux.json)。无需先安装 8.6。
- [8.6 首页](visual27/old-100-home.png) → [8.7 首页](visual27/new-100-home.png)。[两档 18 组画面对比](visual27/comparison.json)的控件、位置与样式一致，像素差仅限版本号。[100% 和 150% 的同机复测](INTERACTION.md)中，8.7 的 780 次热交互都低于 50 ms，最高 P95 为 34.600 ms。
- [#34](https://github.com/PT-David/personal-vps/pull/34) `d1bb79a8` → [#35 已审 8.6](https://github.com/PT-David/personal-vps/commit/9e5719fb8cbd18af4678f8f2917aff472298ac8f) → [本批产品与 ZIP](https://github.com/PT-David/personal-vps/commit/e6ce80060f7ee0b0448525827b6662c765e710d3) `e6ce80060f7ee0b0448525827b6662c765e710d3` → [原程序验收](https://github.com/PT-David/personal-vps/commit/db1fa2fb17857e2bf4b58f60c80f231b042bb02a) `db1fa2fb`。沿用 #35，等待 Work 独立复核。
- [#31 修复](https://github.com/PT-David/personal-vps/pull/31#issuecomment-8274739821)和[适配本包的验收工具](https://github.com/PT-David/personal-vps/pull/31#issuecomment-8275018058)独立提交 `6c0cf8fc4a2c0df851f01c7764c497aa44793f47`。Windows 上的 10 项测试通过，108 个反例均被拒绝。尚无真实网卡验收记录，`accepted=false`。[#28](https://github.com/PT-David/personal-vps/issues/28)保持待验。
- [#33 兼容计划](https://github.com/PT-David/personal-vps/issues/33#issuecomment-8275055202)及[操作说明](../../client/PPM.md)沿用 8.6 与 preview.9 双向离线复验的 16 次比对。交换代码和格式不变。端口实收、独立切换、故障隔离和策略能力另验。不将拒绝 UDP、阻断 UDP 443 和禁止应用绕行视为同一能力。

## 升级与回退

确认已回普通版且 TUN 已关闭，退出两个程序，私密备份整个 `%LOCALAPPDATA%\VPS-P3D2`、v2rayN 安装及数据目录（含数据库和所有 Custom 副本）。保留旧程序，核对试用包摘要后解压到新目录。需 Python 3.10+ 和 Tk。启动 v2rayN 普通版，再双击 `start.cmd`，核对原有组合、规则、绑定和草稿。

要回退时先确认普通版已重载、TUN 已关、网络及防护恢复，再退出两程序。恢复**同一时点**的整套备份并启动旧程序。工作台的本地回退不会自动还原外部副本。隔离试验如失去控制或无法复原，由独立看护恢复快照。
