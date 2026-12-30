# 修订 8.4 · 单个组合的原生 TUN 版

**供 Work 复核 #27。** 三个原普通版可保持原样，只给「智能 HY2」生成一份关联版本。Windows 已验证普通版工作流、四项导入与绑定、选择性更新、恢复及拒绝条件。**真实网卡接管、UAC、系统恢复和防漏尚未验收。请继续日用普通版。**

[下载 Windows 试用 ZIP](https://raw.githubusercontent.com/PT-David/personal-vps/663c769b176973111b94b9990955cd9fe004965c/deployments/nat-home-egress/client/trials/Workbench-r8.4.zip) · [首次、切换和回退步骤](../../client/TUN.md) · [Windows 专项](https://github.com/PT-David/personal-vps/actions/runs/52760907298/job/163301103219) · [原生成器比对](https://github.com/PT-David/personal-vps/actions/runs/52760907298/job/163301103611) · [完整 Windows 回归](https://github.com/PT-David/personal-vps/actions/runs/52760907285/job/163301103304)

| 可复核项 | 记录 |
|---|---|
| 开发起点 | [#29 的 8.3](https://github.com/PT-David/personal-vps/pull/29)，`d8b254b6ae6f17d9b1505e59573575c1b28b1e2b`。独立分支，未合并 |
| 包提交 | [`663c769b176973111b94b9990955cd9fe004965c`](https://github.com/PT-David/personal-vps/commit/663c769b176973111b94b9990955cd9fe004965c)。含 `161a1ce` 的按版本隔离、`20835e7` 的 Windows / DNS / 恢复补强及 `663c769` 的诊断复制修复 |
| ZIP | `Workbench-r8.4.zip`，936,878 字节，101 个条目。已从上面的固定地址重新下载，校对原件、CRC 和 SHA-256 |
| SHA-256 | `4f0a46930eae55e7961be8f87b0bb36f0c39f257ec5ff192038b320524438986` |
| Windows | GitHub 托管 Windows Server 2022，10.0.20348，Python 3.12.10，Tk 8.6.15，系统 96 DPI。未在个人 Windows 10 上运行 |
| 固定上游 | [Windows x64 7.25.6](https://github.com/2dust/v2rayN/releases/tag/7.25.6) 官方包 SHA-256 `9b94718c2a214a246b04dec84b9a27f1f0ced8489c2dd25eb80a0fbb806bd13f`，配套 Xray 26.10.10。GUI、主核心和存在的伴随核心分别[校验文件](../../client/native_tun.py) |

## 先看旧版故障

[三绑定回放](../../tests/replay27.py) 在每个 ZIP 的全新目录中构造已绑定的三普通组合。只改变模拟 GUI 与活动入口基线，草稿不变。读默认勾选，实际只批准一份外部写入，另验带全局需求时的局部 IPv6 前缀。

| ZIP | 计划重建本地 | 可写副本 / 默认勾选 | 本地被换成 TUN | 实际外写 | 退回上次文件 | 接受局部 /64 |
|---|---:|---:|---:|---:|---|---|
| 8.2 | 3 | 3 / 3 | 3 | 1 | 受阻 | 是 |
| 8.3 | 3 | 3 / 3 | 3 | 1 | 受阻 | 是 |
| 8.4 | 0 | 0 / 0 | 0 | 0 | 无需恢复 | 否 |

这解释了为何只取消外部勾选无法保住本地文件。相同旧输入仍须在回放里触发，8.4 还需通过反向切换和真正的逐项恢复。使用 8.2 或 8.3 时，在普通项目上保持普通入口基线，不要切到全局 TUN 后保存。

## 交付变化与保护范围

- [生成](../../client/compose.py) 使用已有版本的入口作锚点。既有独立原生版也保持身份。新版本通过 [关联](../../client/variants.py) 共用规则集与父项的手选线路。入口、生成记录、文件授权、恢复点分开。缺失来源、前置路径、非兼容设置、未知地址族或不匹配的程序都停止。
- 在[原组合详情](../../client/variant_ui.py)按需增加，不批量生成。首次取消不保存，首次确认仅新增一份本地文件。既有三份的字节、时间、版本和授权不动。工作台不操作网卡、不提权、不切节点，不启动第二个运行核心。语法校验仅调用 `run -test`。
- [预览与发布](../../client/publish.py) 显示本地影响、入口与 DNS 变化、外部目标和暂缓项。共用规则变更可能需要重建四个本地版本。按行选择的是**外部副本**。TUN 与上次暂缓项默认不勾，未动的副本仍在用原版本。只移动业务规则位置不算 DNS 编辑。恢复依赖绑定身份及受保护来源，保留旧版、草稿和恢复点需要的文件。
- [入口核对](../../client/inbound_check.py) 分开看 GUI、生成版、副本、运行文件、监听及网卡。分别检查主代理、第二代理、原生 TUN。设备存在与传输成功分别判定。IPv4 和 IPv6 各分完整、局部、未配置及未知，系统启用状态与全局地址另外取证。仅路由时保留原目标，FakeDNS 还原需另看。域名不可见时仍按其他字段和默认策略执行。
- 保留原生五条保护及顺序、系统防护、回环和上游防循环。内部 DNS 路径先于业务规则。用户启用的 UDP 443 阻断、局域网规则与默认项按原顺序生效。保护可能优先时，可选出口比较跳过该行，不归因线路故障。[入口说明与停止条件](../../client/TUN.md)

## 为什么生成路径要独立

对照 v2rayN 7.25.6 源码和下方可复跑试验。下列源码分析不表示已操作系统驱动。

| 观察 | 对操作的影响 |
|---|---|
| [Custom 处理](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Handler/CoreConfigHandler.cs#L16-L82)直接使用 Xray Custom 文件。[前置配置](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Handler/ConfigHandler.cs#L1579-L1609)受前置端口和模式影响 | 已有普通文件不会因开关自动得到原生入口。只支持核实的 Xray 原生路径，拒绝未验证的前置方式 |
| [开关与管理员请求](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/ViewModels/StatusBarViewModel.cs#L431-L474)、[主与前置进程的停启](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Manager/CoreManager.cs#L72-L98) | 仅切节点不能证明提权成功、文件重载或网卡生效。工作台只作检查，拒绝管理员请求就停 |
| [入站逻辑](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayInboundService.cs#L52-L98)、[入口样本](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Sample/SampleTunInbound)、[全局 IPv6](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Common/Utils.cs#L883-L912) | 主代理及 TUN 继承同一嗅探并强制仅路由。第二代理单独继承。系统全局 IPv6 还影响模板输出 |
| [路由生成](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayRoutingService.cs)、[保护样本](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Sample/SampleTunRules) | 完整保留保护顺序与进程条件，不能删规则来使比较变绿 |

[独立比对程序](../../tests/run_oracle27.py) 解开校验过的 7.25.6 源码（SHA-256 `281e34dac217b9b831756dec21d333e050eece6b0a4d7c69f16170a9cdf4a061`），原样编译 ServiceLib，调用 [GenInbounds 和 GenRouting](../../tests/oracle/Program.cs)。[参数矩阵](../../tests/oracle_cases.py) 产生普通 768、原生 768 组。入口字段及路由保护前缀逐项同序相等。上游测试构建提示 YamlDotNet 18.1.0 的 [NU1903 高风险依赖警告](https://github.com/advisories/GHSA-r5w3-c3gf-w53h)，实验不读 YAML，试用 ZIP 不分发该依赖。

## Windows 证据

[操作脚本](../../tests/win27.py) 只在临时目录使用合成项目、真实 WPF 与工作台窗口。普通版在运行，TUN 版始终未选中。下列原图均来自 [同一次专项任务](https://github.com/PT-David/personal-vps/actions/runs/52760907298) 的 `evidence27`，下载时 SHA-256 `b0d22904c283e085cad3da1fe093969a53accbc9af9e5e63c39fd9a9449b3c10`。

| 操作 | 实际核对 | Windows 客户区原图 |
|---|---|---|
| 3 普通 | WPF 为三份 Xray Custom 各分配标识并绑定。六个原节点和路由库未动。重启隔离 WPF，当前普通 HY2、运行文件与监听吻合 | [普通版](win27/win-ordinary.png) · [详情](win27/win-details.png) |
| 仅增 1 | 先取消，再确认只加 TUN · 智能 HY2。三份本地与三份外部文件、版本、时间、绑定、活动选择和运行进程保持原样 | [预览](win27/win-preview.png) · [导入提示](win27/win-import.png) · [四项](win27/win-four.png) |
| 3+1 | WPF 导入第四项，保持未激活，工作台再单独绑定。原来的运行项不变 | [绑定确认](win27/win-bind.png) · [绑定完成](win27/win-bound.png) |
| 改共享设置 | 本地四份重算，实际更新两份指定副本。另两份不动。仍在内存里的旧运行文件未被判为新版本 | [两项更新](win27/win-update.png) · [待更新](win27/win-pending.png) |
| 恢复 | 重启隔离 WPF 加载更新后的普通版，分别恢复两份副本和本地生成记录。第二次重启后原普通文件重新匹配 | [逐项断言](../../tests/win27.py#L182-L258) |
| 拒绝路径 | 在已停止的合成项目中模拟进程归属，测试未见网卡、运行侧 IPv6 局部、开关冲突。真实只读主机观测为 IPv4 / IPv6 启用，未见全局 IPv6 和目标设备 | [无设备](win27/win-entry-absent.png) · [局部](win27/win-entry-partial.png) · [冲突](win27/win-entry-mismatch.png) |

![仅增加一个版本](win27/win-preview.png)

![勾选两个副本](win27/win-update.png)

### 8.2 页面是否保持

[对比脚本](../../tests/visual27.py) 分别解开两个锁定包，在同一任务中预热后截取 100% 和 150% Tk 缩放的 [18 对原图与控件记录](visual27/)。[比较结果](visual27/comparison.json) 显示控件及命中数据一致。两对新增窗口逐像素相同。其他 16 对各差 72 像素，全部在标题的版本末位，边界 `[225,22,234,31]`。这里的 150% 是 Tk 缩放，尚未覆盖物理高分屏或 Windows 切换显示器。

| 视图 | 8.2 | 8.4 |
|---|---|---|
| 首页 | [100%](visual27/old-100-home.png) · [150%](visual27/old-150-home.png) | [100%](visual27/new-100-home.png) · [150%](visual27/new-150-home.png) |
| 节点库 | [100%](visual27/old-100-nodes.png) · [150%](visual27/old-150-nodes.png) | [100%](visual27/new-100-nodes.png) · [150%](visual27/new-150-nodes.png) |
| 规则 | [100%](visual27/old-100-rules.png) · [150%](visual27/old-150-rules.png) | [100%](visual27/new-100-rules.png) · [150%](visual27/new-150-rules.png) |
| 设置 | [100%](visual27/old-100-settings.png) · [150%](visual27/old-150-settings.png) | [100%](visual27/new-100-settings.png) · [150%](visual27/new-150-settings.png) |
| 新增 | [100%](visual27/old-100-add.png) · [150%](visual27/old-150-add.png) | [100%](visual27/new-100-add.png) · [150%](visual27/new-150-add.png) |
| 焦点 | [100%](visual27/old-100-focus.png) · [150%](visual27/old-150-focus.png) | [100%](visual27/new-100-focus.png) · [150%](visual27/new-150-focus.png) |
| 悬停 | [100%](visual27/old-100-hover.png) · [150%](visual27/old-150-hover.png) | [100%](visual27/new-100-hover.png) · [150%](visual27/new-150-hover.png) |
| 按下 | [100%](visual27/old-100-pressed.png) · [150%](visual27/old-150-pressed.png) | [100%](visual27/new-100-pressed.png) · [150%](visual27/new-150-pressed.png) |
| 长名称 | [100%](visual27/old-100-long.png) · [150%](visual27/old-150-long.png) | [100%](visual27/new-100-long.png) · [150%](visual27/new-150-long.png) |

## 回归和复跑

- Windows 专项 58 项通过，包含 [23 个新增用例](../../client/test_variants27.py)，覆盖既有原生项目、四出口、草稿重开、取消、模拟权限不足、首次提交失败、来源不确定、共享更新中断和恢复、卸下、恢复点及历史清理。另跑中文空格路径启动、8.3 升级、真实 WPF、界面对比和上游比对。各组有交集，不累计报数。
- [DNS 接收端实验](../../tests/dns27.py) 使用真实 Xray 和仅回环的受控响应，业务兜底为 HOME。旧路径两次均到 HOME，新路径直接解析请求到 direct，远程解析请求到 LC。两次分别核对事务标识及返回 A 记录。未启用系统 DNS 接管。
- Windows 完整解包回归 **330 项全部通过**，用时 538.588 秒。真实 WPF 首次设置、导入与恢复、无 TUN 归档比较、原生和 Custom 路由核对各步骤均通过。五条[回环保护对照](../../tests/guards23.py)分别落到阻断、阻断、DNS、direct 和 DNS。 Linux 实际解包 330 项，328 通过、2 个 Windows 专属跳过。曾发现脱敏复制中地址族元组经 JSON 回读变成列表，已统一为列表并增加回读相等断言。
- 在全新隔离 Windows runner 以 [专项工作流](../../../../.github/workflows/workbench-native.yml) 和 [完整工作流](../../../../.github/workflows/p3d-windows.yml) 的命令复跑。不要在已有客户端或普通用户目录直接调用 WPF 脚本。只核对界面证据可在仓库 `deployments/nat-home-egress/tests` 执行 `python -B -c "from pathlib import Path; import visual27; visual27.audit(Path('../reports/r8.4/visual27'))"`，仅解析 PNG 与 JSON。

## 升级与回退

1. 关闭工作台和 v2rayN，将 `%LOCALAPPDATA%\VPS-P3D2` 与 v2rayN 完整安装、数据目录及 Custom 一起做同一时点的本机备份。不要分享备份。将 ZIP 解压到新目录，核对 SHA-256 后运行 `start.cmd`。原有项目无需重新导入。
2. 平常继续使用普通版。首次只在可恢复隔离机按 [TUN.md](../../client/TUN.md) 操作。在开关关闭、已绑定普通 HY2 确实运行时，从「组合详情 → 增加 TUN 版」创建。手动导入并单独绑定，保持未激活。真实启用和系统恢复归 #28，未验证前不推荐日用。
3. 返回时先选原普通版、重启服务，再关 TUN，核对文件和系统状态。无需先生成新文件。要卸下，确认普通版已恢复后只解除新版本绑定，再删除该组合。外部文件不会被工作台删除。若网络、防护或设备状态不符，停止请求，从隔离机控制台恢复快照。
4. 已用关联版本后，旧程序不识别新字段。回旧程序前退出两者，成套恢复同一时点备份，切回旧目录。不要让旧程序直接写新项目。

未操作真实客户端、VPS、系统网络或 PPM。未合并、未正式发布。请 Work 独立复核，尤其是首次三份不动、定向副本、旧版反例和恢复条件。
