# 修订 8.5 · 一套规则，按需增加 TUN 版

**日常仍选普通版。** v2rayN 7.25.6 的完整 Xray Custom 始终复制所选文件。开关无法给同一条记录增删原生入口。保留原有三个普通组合，需要时只给指定组合增加一个独立 Custom。工作台只在用户打开检查时读取状态，退出后可继续使用。真实网卡接管与恢复尚未验收。

[下载 Windows 试用 ZIP](https://raw.githubusercontent.com/PT-David/personal-vps/bb16b947064146c6c5c2813643af8326cbc48e03/deployments/nat-home-egress/client/trials/Workbench-r8.5.zip) · [Windows 运行记录](https://github.com/PT-David/personal-vps/actions/runs/52979254917/job/164034087818) · [使用与恢复](../../client/TUN.md) · [逐件摘要](SHA256SUMS) · [任务 #32](https://github.com/PT-David/personal-vps/issues/32)

| 项目 | 记录 |
|---|---|
| 来源 | 继承 [#30 保存修复](https://github.com/PT-David/personal-vps/pull/30#issuecomment-8256197322) `09b46425dd817b8ce37b277b5ea0d3158967a438` 和[验收记录](https://github.com/PT-David/personal-vps/blob/7282b4c6a9b33b1d485291ec3cfb44b0b781eb79/deployments/nat-home-egress/reports/r8.4.1/README.md) `7282b4c6a9b33b1d485291ec3cfb44b0b781eb79`。已有 20 组对照独立保留 |
| 本次提交 | [`bb16b947064146c6c5c2813643af8326cbc48e03`](https://github.com/PT-David/personal-vps/commit/bb16b947064146c6c5c2813643af8326cbc48e03)，`Workbench-r8.5.zip`，104 项，955158 字节 |
| SHA-256 | `5de7a63a23020c575751ac3a5f73055ff3286ad561349b64785d9746c0d009f7`。已回下载核对清单、摘要与 CRC |
| Windows | 隔离的 Windows Server 2022，官方 x64 7.25.6 ZIP SHA-256 `9b94718c2a214a246b04dec84b9a27f1f0ced8489c2dd25eb80a0fbb806bd13f`，配套 Xray 26.10.10，核心 SHA-256 `accbc95197799903338d59796dff54f79e854cea6cfc87be9c9949211f9a96e6` |
| 复跑 | [工作流](../../../../.github/workflows/workbench-single.yml)从固定包解压至中文带空格的临时目录，启动自检，执行下列专项及全套测试。Windows 351 项全部通过，646.916 秒。Linux 的同包 351 项中 349 通过、仅 Windows 的 2 项跳过，285.755 秒 |

## 单条目判定

[上游文件分派](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Handler/CoreConfigHandler.cs#L16-L82) · [额外 Socks 的条件](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Handler/ConfigHandler.cs#L1579-L1609) · [核心启动](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Manager/CoreManager.cs#L65-L99)

用[测试程序](../../tests/custom32.py)核对 7.25.6 [源码摘要](../../tests/run_oracle27.py)，编译原 ServiceLib，使用[最小调用](../../tests/oracle/Custom32.cs)在 Windows 上执行 `GetPreSocksItem` 和 `GenerateClientConfig`。每组固定 IndexId、路径和数据，使用 Windows 上下文依次设为关、开、关。完整文件来自合成项目，VLESS、固定 HY2、跳跃 HY2 各自测普通和原生两版，PreSocksPort 分别为空和整数 0。

| 输入 | 关 | 开 | 再关 | 结果 |
|---|---|---|---|---|
| 普通文件 | 两个 mixed | 两个 mixed | 两个 mixed | 6 次开仍缺原生入口 |
| 原生文件 | 两个 mixed 加 TUN | 两个 mixed 加 TUN | 两个 mixed 加 TUN | 12 次关仍含原生入口 |

**[36 次文件逐字节一致](lib32/static-custom.json)**，前置上下文均为空，18 次开关意图与入口冲突。Linux 编译对照同结果。此处切换的是原库中的配置标志，未在运行中的 GUI 打开系统接管。编译固定上游源码有 NU1903 警告（YamlDotNet 18.1.0）。该对照只处理合成 JSON，试用 ZIP 未附带此依赖。

不引入前置、单出站或改写 GUI 全局规则。轮换同一副本会失去独立授权、内容校验和可直接退回的普通文件，本次保留两个不同绑定。无需工作台接管重启，不试验单文件覆盖。额外 Socks 端口只接受空或整数 0。

## 普通版的真实切换与收包

[Windows 驱动](../../tests/switch32.py)在一次性目录准备合成数据，用原版 WPF 导入并激活普通节点。首次 VLESS 成功后只新增、导入并绑定一个原生副本，不激活。确认原有三份文件不变。用旧进程句柄、GetProcessTimes 和新实例创建时间核对顺序，所有切换均先退出。主次监听复核 PID 与创建时间，运行文件与所选副本逐字节一致，父进程下只看到预期的主核心。生成时额外执行的版本和语法检查完成后退出，不作为流量进程。未启动自动测速、前置、PPM 或 TUN。

| 从上一步切到 | 旧退出至新创建 | 工作台检查 VLESS 这一对 |
|---|---:|---|
| VLESS | 202.8928 ms | [两份一致](switch32/wpf-0.png) |
| 固定 HY2 | 201.3893 ms | [另选了其他节点，暂停](switch32/wpf-1.png) |
| 跳跃 HY2 | 210.4088 ms | [仍暂停](switch32/wpf-2.png) |
| 回到 VLESS | 209.8601 ms | [重新匹配](switch32/wpf-3.png) |

[每次两入口及接收结果](switch32/ordinary.json)。两端口各测四种 SOCKS 只提交回环 IPv4 的请求。16 次无 SNI 或无 Host，接收端核字节并回执。16 次后续可见拒绝域名的 TLS SNI 或 HTTP Host，接收端在 0.8 秒观察窗内无到达。没有把 SOCKS 应答当成上游成功。此处确认本地混合监听与规则效果，不代表公网代理线路、UDP 跳跃或真实网卡流量。

![切回 VLESS 后的工作台检查](switch32/wpf-3.png)

## 业务规则、保护与中断

在[新增回归](../../client/test_single32.py)中显式为三个组合建立配对，只改一次共用规则，逐一比对六份生成文件，未授权写入的副本全部保持待更新。[切换检查](../../client/single_core.py)独立读取活动项、运行文件、授权、副本、主次进程和设备状态，遇冲突显示下一步。对已有配对的工程，手动独立取样前须先回普通版，关闭 TUN 并退出 v2rayN，无法核实即停止。不会杀进程。

| 证据层次 | 已确认 | 仍须另验 |
|---|---|---|
| 文件与离线匹配 | 代理出站、默认及业务顺序一致。精确域名、后缀、IPv4、IPv6 和 UDP 443 阻断按原顺序。前置 IP 条件未决、限进程或入口时保留不确定 | 原生入口的真实首包、DNS、IPv6 部分覆盖与实际去向 |
| 额外保护 | 原生版先保留五条防护、内部解析、专用 DNS 出站、WFP 与防回环设置。原生入口仅路由，第二代理按原配置。未知设置或防护缺失停止 | 入口标签、进程归属、无名 IP、嗅探排除或不可见名称会改变可匹配条件，不能保证两种入口流量等价 |
| 注入故障 | 普通 → 原生 → 普通、重开、切走再回、权限不足、进程复用、主次冲突、启动中断、重读时配置变化及副本失效。继承更新回滚与中断恢复测试 | 真实提权取消、驱动失败、异常退出后的网络恢复 |
| 网卡与共存 | 同名在用设备和部分已知隧道标志可触发停止。无法读取时不予确认 | [#28](https://github.com/PT-David/personal-vps/issues/28) 与 [#31](https://github.com/PT-David/personal-vps/pull/31) 负责设备归属、接收、恢复与 PPM 双端口共存。当前没有可恢复的授权网卡实验室，未启用真实 TUN |

以下均为 **Windows 真实窗口、注入的合成观测**，用于复查提示。没有实际启停网卡。

[开关已开但文件普通](switch32/switch-on-ordinary.png) · [已关仍有 TUN](switch32/switch-off-native.png) · [原生文件匹配但接管未验](switch32/native-file-fixture.png) · [额外核心](switch32/extra-core.png) · [另一副本待写入](switch32/stale-copy.png)

[8.2 与本包](visual27/trials.json) 的 [18 对窗口](visual27/comparison.json) 控件一致，16 对只有版本号所在的 62 像素不同，两对相同。实际系统 96 DPI，Tk 两档缩放。[首页](visual27/new-100-home.png) · [按下](visual27/new-100-pressed.png) · [长名称](visual27/new-150-long.png)。检查按需后台执行，未替换原布局、字体或带框按钮。未新增性能跑分。

## 升级、切换与回退

1. 两程序退出后备份工作台本地目录 `%LOCALAPPDATA%\VPS-P3D2`、v2rayN 安装和数据目录，含 Custom 副本。ZIP 解压到新文件夹，使用已有 Python 3.10+ 和 Tk，运行 `start.cmd`。沿用既有三个普通组合，无需生成第四项。[8.4.1 升级回退](../../tests/upgrade19.py)已核对三绑定、两草稿及整份恢复后的字节。
2. 只有具备授权控制台与可还原快照的隔离机才试原生。普通版已运行且匹配时，组合详情 → 增加 TUN 版 → 预览确认。独立导入新 Custom，额外 Socks 留空，绑定后从任一版的组合详情打开「切换检查」。共用规则修改后按行授权更新，副本待写或待核对时先停。正常使用不需要让工作台常驻。
3. 仅限上述隔离机，在原生模式、权限和防护确认后按[操作说明](../../client/TUN.md)选择对应版并重载。返回先选已核对的普通版、重启服务再关开关。核实监听、网卡、DNS、路由和防护回到基线。有异常立即停止，保留证据，从控制台恢复快照。勿按名称终止进程。
4. 降级先确认已回普通版，退出两程序，还原同一时点整份备份，启动旧程序。不要混用新旧数据。

本批仅提交增量给 Work 独立复审，无合并、正式发布或用户环境操作。
