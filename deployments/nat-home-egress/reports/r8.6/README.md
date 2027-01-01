# 修订 8.6 · 工作台向 PPM 离线交接

**交接文件已经由工作台生成。** 取下方同一份 ZIP，以 `plans/01-original.json` 开始。请 PPM 原开发与独立审核对话分别保留实测版本、输入摘要和前后状态，直接使用原文件。**本次只完成工作台端。** 尚未在 PPM 内导入，没有双端口或真实网卡实测结论。

[PPM 复验文件 ZIP](https://raw.githubusercontent.com/PT-David/personal-vps/7d2c5c92dd193f70b42a4386f0b0b8f879fc1ab8/deployments/nat-home-egress/tests/handoff33/Workbench-PPM-fixtures-v1.zip) · [A/B 初版原文件](https://raw.githubusercontent.com/PT-David/personal-vps/7d2c5c92dd193f70b42a4386f0b0b8f879fc1ab8/deployments/nat-home-egress/tests/handoff33/plans/01-original.json) · [只更新 A](https://raw.githubusercontent.com/PT-David/personal-vps/7d2c5c92dd193f70b42a4386f0b0b8f879fc1ab8/deployments/nat-home-egress/tests/handoff33/plans/02-update-A.json) · [逐件 SHA-256](../../tests/handoff33/SHA256SUMS)

[Windows 8.6 试用 ZIP](https://raw.githubusercontent.com/PT-David/personal-vps/7d2c5c92dd193f70b42a4386f0b0b8f879fc1ab8/deployments/nat-home-egress/client/trials/Workbench-r8.6.zip) · [Windows 运行](https://github.com/PT-David/personal-vps/actions/runs/52982803878/job/164045863403) · [工作台操作与恢复](../../client/PPM.md) · [任务 #33](https://github.com/PT-David/personal-vps/issues/33)

| 项目 | 固定记录 |
|---|---|
| 起点 | [#34](https://github.com/PT-David/personal-vps/pull/34) 的 `d1bb79a8adf41f86d2b69fc72ffd8ba681924d14`。沿用普通保存隔离、单核心检查和现有三个普通组合 |
| 实现、试用包与交接文件 | [`7d2c5c92dd193f70b42a4386f0b0b8f879fc1ab8`](https://github.com/PT-David/personal-vps/commit/7d2c5c92dd193f70b42a4386f0b0b8f879fc1ab8) |
| Workbench-r8.6.zip | 113 项，989117 字节。`2ec5b1172a11698006852168fa14ac48763d5e38d8e94847983dcdcfc386a527` |
| Workbench-PPM-fixtures-v1.zip | 21 项，27804 字节。`0c320eea6d2a3b37fce08ef9a43a056bdbb603108e9964f3a87fe858586a7ad2` |
| 01-original.json | `b40538f13c480c57b385cd2ca05ebc933acc890a9ce9411d6702bbacce2517a5`。解码后与 #33 已解析样例逐字段相同 |
| 02-update-A.json | `420867abfea9ddd4c52f155f1f2cd78417888d558dcc696b2365d20c0caf6c67` |
| 边界 | 严格采用合成身份。未读写 PPM Data、用户配置、VPS 或系统网络。未向仓库上传 PPM 包、节点材料、运行目录或真实流量 |

## 从实际窗口开始

1. 首页选一个**已生成的普通组合** → [组合详情](export33/entry.png) → 导出 PPM 方案。只在详情增加入口，首页和原单套导出流程保留。
2. 勾选 A、B，选择独立的无凭据清单，逐条确认线路。只显示同协议候选。[缺一条映射](export33/mapping.png)时不能保存。[全部对应](export33/ready.png)后预览。重名的组合、出口或线路不按显示名称猜测。
3. 查看[组合、修订和默认出口](export33/preview.png)，按需[核对规则](export33/rules.png)或点击「来源与摘要」。确认并另存新文件。重开后可以[只选 A](export33/only-A.png)。[不兼容条件](export33/refused.png)逐行列出并停止整包。
4. 外部文件交给接收端预览。本地不自动启用联动，不改 v2rayN Custom 或 PPM 设置，工作台可关闭。

![Windows 合成项目实际确认页](export33/preview.png)

**来源与身份。** [导出器](../../client/exchange.py)只取已生成快照，不允许把选择项的草稿混入。TUN 派生版复用普通版业务规则，入口、监听、出站、路径、私有身份摘要均不进入方案。老的 `policy.export_rules` 保留。[格式校验](../../client/ppm_plan.py)对未知字段、版本、重复键、无效 ID、修订、超限及不完整绑定停止。边界为 2 MiB、64 套规则、128 组合。

**本机对应。** [候选清单](../../tests/handoff33/catalog/lines.json)是独立的 `ppm-node-catalog` v1 输入。PPM 端须确认此格式并自行生成，当前仅使用受控合成清单。`catalogId` 标记本机来源，`nodeId` 是对方本机线路，`identityId` 为独立不透明编号，身份更换时必须换号。仅 `nodeId/kind` 进入 v1 绑定。工作台按自身稳定节点、逻辑出口、协议和已确认身份留本机记录。重名以编号核对。换机、清单减项、替换或协议变化须重核。无凭据清单本身不证明线路可用或可信。

**重复交接。** [本地记录](../../client/exchange_store.py)位于版本目录之外。导出前后复查已生成版本、清单及记录。全新目标、同目录临时文件、锁内先保留修订、只创建不覆盖。预留后中断会显示上次摘要。换目录的副本要明确按新来源开始。旧组合不能同 ID 改属其他规则集。已交付的共享组合是保守依赖范围，工作台没有对方安装清单。整盘恢复可能连本地记录一同回滚，须由接收方再次拒绝旧版或同版改写。详细约定见 [PPM.md](../../client/PPM.md)。

## 接收团队复跑顺序

所有路径相对于 [tests/handoff33](../../tests/handoff33)。在独立测试环境准备清单所列合成 ID，不改 JSON。A 为 `d` 重复 32 次，B 为 `e` 重复 32 次，A 跳跃为 `9` 重复 32 次。VLESS 的 LC、HOME 分别对应本机编号尾号 1、4。组合名均为「同名」。记录中以下成对结果按 `example.org`、`example.net` 排列。前者命中精确域名，后者走默认。子域 `sub.example.org` 也应走默认。

| 工作台实际文件 | 预期导入与复查 |
|---|---|
| [01 初版](../../tests/handoff33/plans/01-original.json) | A、B 都为规则 v1 / 组合 v1。A 走 HOME、LC，B 走 LC、HOME。分别核对已选、仅备选、重开与固定线路 |
| [02 只更新 A](../../tests/handoff33/plans/02-update-A.json) | 仅 A v2 / v2，改为 LC、HOME。B 不变。用接收端的单组回退验证 A 恢复，B 不变。后续测试请从更新后快照继续 |
| [03 双组合对照](../../tests/handoff33/plans/03-both-after-update.json) | A 同 02，B 逐字段同 01。按幂等重入检查，不应重复新增 |
| [04 仅换绑定](../../tests/handoff33/plans/04-binding-only.json) | 规则仍 v2，A 组合 v3。LC 改为本机尾号 7，B 仍用 1 |
| [05 加跳跃](../../tests/handoff33/plans/05-add-hop.json) | A 组合 v3 与跳跃 v1 共用规则 v2。跳跃 LC/HOME 为 5、6，kind 为 HY2-hop |
| [06 共享升级](../../tests/handoff33/plans/06-shared.json) | 规则 v3，A v4、跳跃 v2，均为 HOME、LC。共享规则须成组更新和回退，B 不变 |
| [07 本地回退再发布](../../tests/handoff33/plans/07-republish-after-rollback.json) | 内容恢复为 LC、HOME，交换规则升到 v4，A v5、跳跃 v3。此前收到的原版本不可当新版本重放 |
| [08 四个自定义出口](../../tests/handoff33/plans/08-four-exits.json) | 无 LC/HOME。`place0.example` 至 `place3.example` 对应尾号 0a 至 0d。首条停用，`private.example` 及子域阻断，其余默认 0d |
| [09 B 与固定 HY2](../../tests/handoff33/plans/09-B-and-fixed.json) | B 仍与 01 相同，另一个组合与 B 同规则，协议 HY2，LC/HOME 尾号 8、9 |

- [producer](../../tests/handoff33/producer) 中 3 份是工作台的拒绝记录。缺映射、已交接的跳跃组合缺席、日常规则 6 处不兼容均没有生成方案。第 6 条合法规则不会被单独放行。
- [reject](../../tests/handoff33/reject) 是从实际文件**故意改坏**的 7 个接收端试件。新库测重复键、未知字段、未知版本、UDP 443 与未知本机引用。01 后测同版改写，05 后测漏交跳跃依赖。02 后重放 01 检查旧版。逐次检查取消、错误、写入中断与恢复都保留上一可用状态。后三类状态或身份问题不能只由 JSON 结构判定。
- [工作台本身的试匹配](matcher.json)从回下载的同一 ZIP 重读 9 份方案，50 次检查了首个生效行、默认、后缀、阻断及对应编号。[复跑脚本](verify_handoff.py)只调用当前工作台匹配器，不启动代理或读取 PPM。

## 测试与复现

| 层次 | 结果 |
|---|---|
| Windows Server 2022 | Python 3.12.10、Tk 8.6.15、实际系统约 96 DPI。固定官方 v2rayN 7.25.6 x64 包和配套 Xray 26.10.10。Windows 375 项全部通过，575.695 秒 |
| 真实导出 | [合成项目](../../client/test_exchange33.py)使用随机本机节点、认证材料、端口与临时目录，调用 `publish.save` 生成 Custom。构造期间调用固定 Xray 版本与语法检查，使用合成客户端数据和版本查询桩。导出自身不访问数据库、进程或套接字。只固定公开项目编号以匹配工单 |
| 同字节核验 | [重建驱动](../../tests/handoff33.py)在 Linux 与 Windows 各自双次重建。Windows 对 20 个文件、清单及 ZIP 共 22 项逐件核对。已独立回下载程序 ZIP、交接 ZIP 和 01 原件，检查摘要、清单及 CRC |
| 窗口交付 | [窗口驱动](../../tests/export33.py)使用真实 Tk 控件，操作原生文件选取时由测试提供路径。首次确认、取消不写、重开记住 2 条映射、仅 A 更新与 6 行拒绝均有[记录](export33/ui.json)。保存文件与 01、02 原件逐字节相同 |
| 兼容和恢复 | [上版升级](../../tests/upgrade19.py)用 8.5 原 ZIP 核对 3 个绑定、两草稿、撤销与整份恢复。[中断测试](../../client/test_ledger33.py)覆盖竞争窗口、硬链接、磁盘写满、替换、交付前后中断、回退与重试等 |
| 原界面 | [18 对控件比对](visual27/comparison.json)与 [8.2 原 ZIP](visual27/trials.json)一致。16 对仅版本号区域的 64 像素变化，另两对相同。[首页](visual27/new-100-home.png) · [按钮按下](visual27/new-100-pressed.png) · [长名称](visual27/new-150-long.png)。导出入口延迟加载、预览在后台执行。另附 [8.4 与 8.6 的同机测量及原界面对照](INTERACTION.md) |
| Linux | 回下载的同包 375 项，373 通过，2 个 Windows 专项跳过，282.170 秒。新增 24 项单独通过 |

[Windows 复跑工作流](../../../../.github/workflows/workbench-exchange.yml)只取隔离临时目录。审阅者在固定提交的 `deployments/nat-home-egress` 下可先运行 `python -I -B -X utf8 reports/r8.6/verify_handoff.py`。另在有固定核心的隔离环境按工作流设置 `P3_CORE`，使用 `python -I -B -X utf8 tests/handoff33.py` 双次重建并输出摘要。显式传入不存在的输出目录可保留新副本。工作流中的打包、UI、升级与全套测试均应保留。[本报告证据摘要](SHA256SUMS)。

## 升级和回退

[直接跨版补测](INTERACTION.md#跳过中间版本时的恢复检查)在隔离 Linux 桌面用 8.4、8.4.1 和 8.5 三份原 ZIP 的合成项目直接升级至 8.6，三项均能恢复原绑定与草稿。Windows 实测为 8.5 → 8.6。8.6 也通过普通保存和重开的 20 组对照。

退出两程序，备份 `%LOCALAPPDATA%\VPS-P3D2` 和同一时点的 v2rayN 程序、数据及 Custom。完整解压至新目录，用自带 Tk 的 Python 3.10+ 运行 `start.cmd`。不用重新绑定，也不需要增加 TUN 版。取消预览即可退出本次交接。降版时保留已交付原件及最新本地交换记录，关闭程序，恢复同一时点完整备份并核对三绑定和草稿。接收端撤销必须单独完成。

## 尚待复验

1. **PPM 原开发与独立审核**用上面同一摘要、同一字节复测本机清单、导入、双端口、切换、错误和回退。智能端口分别测显式域名、合法未命中、纯 IP、可见 SNI / HTTP Host、冲突、ECH 和超时。仅选中且本次允许识别的端口可尝试首包判断。无名或不确定时不能暗中直连。以受控接收端回执为准，另验固定端口不受影响。
2. **两端共同**补齐日常规则的作用范围与动作语义前，保留整包拒绝。有限域名样例不能证明日常 DNS、UDP 443、局域网、IP 或进程条件等价。
3. **#28 / #31** 负责真实单 TUN、两固定端口与导入后的共存和恢复。没有授权可恢复网卡时仍待验。

仅交 Work 独立复审。请保持 #6、#33 开放，暂不合并或正式发布。
