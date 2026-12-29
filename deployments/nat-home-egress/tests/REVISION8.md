# 智能节点工作台 · 修订 8 试用验收

[任务 #19](https://github.com/PT-David/personal-vps/issues/19) · [实机反馈](https://github.com/PT-David/personal-vps/issues/19#issuecomment-8190579006) · [带宽和传输兼容用例](https://github.com/PT-David/personal-vps/issues/19#issuecomment-8191525374) · [修订 7 复审](https://github.com/PT-David/personal-vps/pull/20#issuecomment-8189298632)

**交给 Work 独立复审。** [下载 Windows 试用 ZIP](https://raw.githubusercontent.com/PT-David/personal-vps/49b1f7c928d0fd5b78ee75dad73c474e36f05ef7/deployments/nat-home-egress/client/trials/Workbench-r8.zip)　869426 字节，87 个文件。已从这个固定链接下载，与提交文件逐字节核对并检查 ZIP 完整性。

| 项目 | 记录 |
|---|---|
| 修订 7 基线 | [e4167fe447f9a4e64dd2b4f440f3014d5155e965](https://github.com/PT-David/personal-vps/commit/e4167fe447f9a4e64dd2b4f440f3014d5155e965) |
| 修订 8 程序和试用包 | [49b1f7c928d0fd5b78ee75dad73c474e36f05ef7](https://github.com/PT-David/personal-vps/commit/49b1f7c928d0fd5b78ee75dad73c474e36f05ef7) |
| SHA-256 | `7ec612594a4b4cbdfc23c8d175b50c5ad54bd2c4e9a0cac8694d81999ae45271` |
| Windows 实跑 | [试用包作业](https://github.com/PT-David/personal-vps/actions/runs/52573729205/job/162672261107) · [测试定义](../../../.github/workflows/p3d-windows.yml) · 增量 PR 列出最后一次完整作业及结论 |

## 先看最常用的三件事

- **查一个网站。** 首页选中组合按 Enter，逐行看出口、协议、跳跃和明确引用。用「试匹配」核对具体域名的首条生效规则或默认去向。含 IP、进程等未知条件时看条件提示。默认出口覆盖的网站无法列尽。
- **查正在用哪份配置。** 首页点「检查 v2rayN 当前节点」。活动项、绑定副本、运行文件和监听进程分别核对。只读检查不会切换节点或发起公网请求。若显示「已加载，来源有变」，点「查看哪些节点变了」。
- **查每个出口的观测结果。** 设置与诊断 → 可选出口验证。主动建立对照，再比较当前组合。无需 TUN。点出口名查看可能受影响的规则。这里只显示已生成组合实际引用的代理出口。两条代理加第三个网站「本机直连」时，仍只对两条代理取样。真实直连会向目标暴露本机公网地址。

**只有两个代理时的试法。** 给第三个网站添加精确规则，将去向设为「本机直连」。在「分流规则 → 试匹配」输入同一个域名，核对规则序号和去向。[打开离线试匹配原图](examples/r8/explicit-direct.png)。这次样例用 `third.example.org`，另核对了莱卡云和默认家宽。离线界面没有请求检测站，单独的回环测试只为两个代理各取一次样、比较一次。

首页「复制」沿用同一套规则。要单独试改，先在「分流规则」选择「独立复制」，再把新组合的「引用规则集」切到副本。见[操作指南](../client/guide.html)、[内置 FAQ](../client/faq.html)和[升级说明](#升级与回退)。

## Windows 实跑截图

Windows Server 2022 隔离作业，从校验过的官方 v2rayN 7.25.6 包启动 WPF 和 Xray 26.10.10（701af60）。下图是该作业实际打开的工作台窗口。节点、名称和地址均为合成数据。站名用于分流判断，四出口回显来自本机接收端，双出口回显由测试脚本提供。Windows 图片来自[作业归档](https://github.com/PT-David/personal-vps/actions/runs/52573729205/artifacts/18165774219)，下表保留原图，归档过期后仍可查看。

归档 SHA-256 `9c3de4f8a458431aac52233eb81121bce4b864dea66fba91cb6801d30d149513`。

| 日本拒绝连接，其他三行保留结果 | 点击日本查看线路和受影响规则 |
|---|---|
| [![日本失败](examples/r8/win-partial.png)](examples/r8/win-partial.png) | [![日本引用](examples/r8/win-impact.png)](examples/r8/win-impact.png) |
| **日美回显相同，无法区分** | **家宽地址变化，保留原对照** |
| [![地址相同](examples/r8/win-shared.png)](examples/r8/win-shared.png) | [![地址变化](examples/r8/win-changed.png)](examples/r8/win-changed.png) |
| **选择备用时，实际仍在日常组合** | **手动切换后，备用四路重新取样** |
| [![当前与目标不一致](examples/r8/win-switch.png)](examples/r8/win-switch.png) | [![备用结果](examples/r8/win-backup.png)](examples/r8/win-backup.png) |

**旧双出口正常显示两行**　[查看原图](examples/r8/win-pair.png)

![双出口](examples/r8/win-pair.png)

### 带宽变化的处理过程

| ① 原配置仍在运行，来源有变 | ② 定位到继承全局带宽的节点 |
|---|---|
| [![刷新前](examples/r8/win-before.png)](examples/r8/win-before.png) | [![变化类别](examples/r8/win-source.png)](examples/r8/win-source.png) |
| **③ 仅固定 HY2 一份副本需要写入** | **④ 手动重载后，重新核对一致** |
| [![一份副本](examples/r8/win-one.png)](examples/r8/win-one.png) | [![重载后](examples/r8/win-after.png)](examples/r8/win-after.png) |

[原生核对脚本](native19.py) 用六个合成节点和三份绑定，对照 WPF 生成的固定 HY2 配置。全局上下行从 100/100 调整到 0/0，双向继承的一条从 Brutal 变为 BBR，另五条保持原样。核对类别为继承带宽、拥塞控制。取消刷新后检查原件，再确认更新一份，重载后重新核对。核验窗口的双出口回显使用隔离样本。

兼容范围见 v2rayN 7.25.6 的 [HY2 分支](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayOutboundService.cs#L261-L315)、[带宽继承](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayOutboundService.cs#L515-L550)及 [Finalmask 覆盖](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayOutboundService.cs#L647-L650)。仅在适配的 Xray HY2 分支接受已证实无效的 `GrpcMode`、`XhttpMode` 残留。分别测单字段、两者共存、节点显式 0、正值、单向继承、Finalmask 和非活动组合。未知附加字段即使值为 0 或 false 仍拦截，未知 Network 单列。保留证书固定、身份和实际传输检查。不改源数据库。
### 固定 HY2 活动期间，只改一条备用线路

[测试脚本](native19.py)每次复制一套独立的合成客户端，启动前只改指定字段。两次分别核对实际活动的固定 HY2、三份副本的内容及修改时间、绑定表、源节点、运行文件和客户端设置。两次均禁止发起出口检测。第二次还在存在其他草稿时完成纯本地删除。

| 只改备用 VLESS 的端口 | 只改跳跃 HY2 的间隔 |
|---|---|
| [首页仍匹配](examples/r8/win-inactive-port.png) · [仅备用 VLESS 受影响](examples/r8/win-category-port.png) | [首页仍匹配](examples/r8/win-inactive-interval.png) · [仅跳跃 HY2 受影响](examples/r8/win-category-interval.png) |

**只删除未引用的测试集。** [确认只写本地](examples/r8/win-delete-only.png) → [自动核对后保留删除回执](examples/r8/win-delete-receipt.png) → [重开后只剩原规则集](examples/r8/win-delete-done.png)。空出口仍为未发布草稿。已检查过活动节点时，先前的自动复核会盖掉回执。新增回归覆盖自动复核成功和当前来源有变化两种结果，后者同时显示变化警告。

## 核验与故障定位

| 合成操作 | 已核对的结果 | 复跑入口 |
|---|---|---|
| 日常 → TCP 备用 | 两份 Custom 的四个精确域名 A、B、C、D 分别为台湾家宽、莱卡云、日本、美国，E 未命中走默认莱卡云。日常依次为固定 HY2、跳跃 HY2、VLESS、固定 HY2。备用全为 VLESS | [verify19.py](verify19.py)、[multi18.py](multi18.py) |
| 日本拒绝或超时 | C 失败，另外三行独立保留。其他出口和直连接收端未收到 C 的请求。缺少对照、检测条件受阻的行不会补发到其他线路 | [四个独立接收端](../client/test_receivers19.py) |
| 两路相同或地址变化 | 同 IP 标为「仅凭 IP 无法区分」。地址变化提示重新核对。两种情况都不判为泄漏，原对照保留。只要有一条未知、失败或未测，汇总就不会全通过 | [观测与历史](../client/test_verification19.py) |
| 仅改备用 VLESS 端口或跳跃 HY2 间隔 | 活动固定 HY2 仍能核对，无关变更另列。当前源或共享源变化时，标出涉及的出口与组合，停止复用旧结论。诊断导出省略连接参数 | [来源与作用范围](../client/test_sources19.py) |
| 只完成未引用规则集删除 | 仅当新项目恰好是旧项目去掉这些未引用规则集时走本地保存。原快照不动，校验并复制原生成文件到新版本。外部副本、其他草稿、撤销栈和待补写项保留。覆盖重开、失败与中断恢复 | [保存边界](../client/publish.py)、[删除回归](../client/test_sources19.py) |
| 节点添加与整套导入 | 新增空出口后取消或添加失败，分组仍在草稿。按原出站集中映射并显示数量、对应线路。普通 proxy 沿用 LC。只有唯一可证实的来源关联才给建议。替换前展示默认出口、现有规则和影响组合，可取消 | [规则导入](../client/setup_ui.py)、[导入回归](../client/test_sources19.py) |

**实际加载与回环观测分开计。** Windows 作业核对 WPF 的活动 ID、运行文件和监听进程。路由试验另起 Xray，保留规则，用四个只接收不转发的本机端点代替上游，另设直连监测。`verify19.py` 共 77 次回环观测，含异常和正常场景 39 次、两个组合的面板操作 28 次、业务和默认去向 10 次。双出口截图用两个模拟回显值。Linux 复跑模拟 WPF 监听归属。上述均未连接用户的节点或公网检测站。

**何时可以比较。** 独立对照逐条走指定线路的临时核心，节点地址需为 IP。当前组合须核实主监听，并能证明该站首条可能生效的是无附加限制、去向正确的精确域名规则。Windows 样例的业务规则在前四条，检测规则在第 5 至 8 条。若不能证明，跳过该行并说明原因。要改变优先级，先预览再明确接受。只写草稿，支持撤销，原业务规则保留。

**结果有效期。** 对照限本次会话 30 分钟。切换核验组合、生成新版本或改变映射后须重新取样。活动项、运行文件或监听进程变化会使当前比较失效。最近 12 次摘要只留在内存，关闭后清空。旧双出口证据无法替新增出口背书。

**当前限制。** [检测站分配](../client/probes.py)保留 LC、HOME 各自的固定站，另有 5 个可给自定义代理出口使用的 HTTPS 站。超出或无法证明路由时保持未核验，不影响正常生成。直连、阻断和仅供 DNS 的去向不做独立公网取样。未检验上游真实握手、站点长期可用性、地理位置、分区 DNS 或整机防漏。

## 补充界面与复跑

以下为 Linux 私有 Xvfb 中从相同 ZIP 启动的 Tk 实图，来源、监听和回显使用合成样本。截图脚本为演示修复而把检测规则置前，业务规则编号与 Windows 样例有别。

| 操作 | 实跑图 |
|---|---|
| 各出口明细，单改日本线路 | [线路和规则](examples/r8/routes.png) · [两份受影响组合](examples/r8/japan-preview.png) |
| 检测条件不明 | [跳过受阻出口](examples/r8/blocked.png) · [优先级预览](examples/r8/priority.png) |
| 只完成未引用规则集删除 | [选择待完成删除](examples/r8/remove.png) → [确认本地范围](examples/r8/local.png) → [重开后的其余草稿](examples/r8/removed.png) |
| 23 个组合共用一个节点 | [核对变化和列表首行](examples/r8/many-sources.png) · [滚至末行，提醒和确认键保持可见](examples/r8/many-end.png) |
| 刷新与导入 | [确认刷新草稿](examples/r8/refresh.png) · [原出站分组](examples/r8/mapping.png) · [整套替换前](examples/r8/replace.png) |

从 `deployments/nat-home-egress/client` 执行。使用带 Tk 的 Python 3.10+、Xvfb、xauth、中文字体、ImageMagick 和已核实的 Xray 26.10.10。环境变量 `P3_CORE` 指向核心绝对路径。浏览器检查另需 Playwright 和 Chromium。先手工核对 ZIP 摘要。Windows 原生项目仅在一次性隔离环境按上述工作流执行。

```sh
scratch=$(mktemp -d)
python3 -I -B -X utf8 ../tests/matrix19.py trials/Workbench-r8.zip
python3 -B ../tests/bundle.py --extract-test "$scratch/trial"
(cd "$scratch/trial" && xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' python3 -B -X utf8 -m unittest -v)
xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' python3 -I -B -X utf8 ../tests/screens19.py trials/Workbench-r8.zip "$scratch/shots" --sha256 7ec612594a4b4cbdfc23c8d175b50c5ad54bd2c4e9a0cac8694d81999ae45271
for task in stage2 multi18 verify19 upgrade18 upgrade19
do
  xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' python3 -B -X utf8 "../tests/$task.py" || exit 1
done
python3 -B -X utf8 ../tests/faq_check.py --browser
```

- Linux 从与下载件一致的 ZIP 运行 257 项，255 项通过，跳过 Windows 目录联接与 Win32 权限两项。另跑焦点与窗口 12 次。长列表回归实际滚到末尾再返回，核对首尾可见内容，避免 Tk 折行尚未计算完时读到临时滚动比例。FAQ 核对 35 个问题、135 个搜索词和 21 张插图，浏览器检查无联网请求。
- [离线排列测试](matrix19.py) 禁止进程、解析及连接。24 种检测行排列 × 6 种默认出口，共 144 组。逐个遮挡并在副本上修复 576 次，另查 240 组前置条件。原业务行、规则 ID、来源和默认去向保持。另验 9 个候选出口的 512 种启用子集 × 11 个默认去向，共 5632 组。包括零代理、单代理、旧双出口、超出可用站数、禁用与 DNS 专用规则。
- [旧规则试匹配](stage2.py) 36 次请求，[多出口回归](multi18.py) 50 次请求及 4 次本地建连首包。专项测试和单元回归存在重叠，不能累加。
- [升级与恢复](upgrade19.py) 使用实际修订 7 ZIP 建立三个绑定、两份草稿。首次打开不改原件。A 分两次只更新日常、再补写备用。B 的活动项、副本、绑定、草稿与撤销均保留。回退本地版本不改外部副本。完整恢复后用旧 ZIP 打开，逐字节一致。[修订 6.1 升级路径](upgrade18.py)也已复跑。

**Windows 测试环境。** [一次中间作业](https://github.com/PT-David/personal-vps/actions/runs/52571953869/job/162666090388)在 WPF 退出后删除临时样例时遇到 WinError 32。现仅对[该临时目录的清理](interaction.py)重试，最多等待 6.3 秒。持续占用、其他权限错误和客户端操作失败仍报错。[Windows 专项](native19.py)用实际占用的临时文件验证首次退避后释放并清理。试用 ZIP 和用户配置写入逻辑均不涉及这项调整。

## 升级与回退

1. 关闭旧工作台和 v2rayN，保留原程序。将整个 `%LOCALAPPDATA%\VPS-P3D2`、对应的 v2rayN 配置、数据库和 Custom 副本配套备份到私密目录。备份包含连接凭据，请勿上传。
2. PowerShell 运行 `Get-FileHash .\Workbench-r8.zip -Algorithm SHA256`。核对上方摘要后完整解压到新目录，双击 `start.cmd`。先核对原有组合、绑定和草稿，已有有效绑定无需重建。更新活动副本后在 v2rayN 手动重启服务。
3. 完整回退时关闭两者，另存当前状态，成套还原旧数据和客户端副本，启动[修订 7](../client/trials/Workbench-r7.zip)并重新核对。只更换程序不能撤销已写入的副本。避免新旧程序同时运行。

本次只提交试用和审核材料。未修改 PPM、用户实际配置、VPS 或系统网络，未合并、未正式发布，未启动第三阶段。
