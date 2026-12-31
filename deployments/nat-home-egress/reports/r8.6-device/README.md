# #28 · 真实网卡和恢复待验

**目前只能推荐普通版。** 本次复核了离线工具和待验顺序。没有获授权、具备独立控制台和可恢复网卡的 Windows 实验室，未让无代理应用通过真实 TUN，也未运行 PPM。请勿在日用机首次试验。

[只读验收 ZIP](https://raw.githubusercontent.com/PT-David/personal-vps/bc422734b96e9e2f296ffc1bfeeb25eb23852b24/deployments/nat-home-egress/tests/device28/Workbench-28-offline-review.zip) · [一页实验顺序](../../tests/device28/README.md) · [记录约定和命令](../../tests/device28/EVIDENCE.md) · [Windows 作业](https://github.com/PT-David/personal-vps/actions/runs/52985169177/job/164053772281) · [原复审](https://github.com/PT-David/personal-vps/pull/31#issuecomment-8253733306)

这是 [#31](https://github.com/PT-David/personal-vps/pull/31) 的**独立验收工具**。要试用工作台本身，请用 [8.6 Windows 应用 ZIP](https://raw.githubusercontent.com/PT-David/personal-vps/7d2c5c92dd193f70b42a4386f0b0b8f879fc1ab8/deployments/nat-home-egress/client/trials/Workbench-r8.6.zip) 和[该版本升级、回退说明](https://github.com/PT-David/personal-vps/blob/b3810b5b486cdd9e46c3a232e350ffbd8c788be7/deployments/nat-home-egress/reports/r8.6/README.md)。本分支沿用既有客户端，未将新应用或用户配置装入验收包。

| 本次增量 | 记录 |
|---|---|
| 原复审点 | `70572f13c9e740fa86f65edaef3dc8dc3b4909bc`。保留历史记录。本轮未重跑回环、未累加历史次数 |
| 工具与 ZIP | [`bc422734b96e9e2f296ffc1bfeeb25eb23852b24`](https://github.com/PT-David/personal-vps/commit/bc422734b96e9e2f296ffc1bfeeb25eb23852b24)。仅新增 [device28](../../tests/device28) 与[独立工作流](../../../../.github/workflows/workbench-device-review.yml) |
| Workbench-28-offline-review.zip | 13 项、75,739 字节，SHA-256 `6a669f6d3af10ba16639883132a5e1b727ce3295798e9c1788691d8077c92f03` |
| 工作台参照 | 8.6 ZIP 的 SHA-256 为 `2ec5b1172a11698006852168fa14ac48763d5e38d8e94847983dcdcfc386a527`。三组普通线路和绑定继续保留。按需派生，单个活动实例，不再验证前置方案 |
| 证据 | [逐件摘要](SHA256SUMS)。Windows 原始产物 `18336864635` 的 ZIP 摘要为 `db3dd4da28910cfdf4b5e661a028578b4ddc87cd90bcde3d0f8aa574fb30cc65`。保留以下四个文件，避免依赖临时作业附件 |

## Windows 实际运行

Windows Server 2022（10.0.20348）、Python 3.12.10、Tk 8.6。在新的中文路径校验 ZIP 摘要、条目、CRC 和源码一致性，从解压目录运行 [5 项测试](../../tests/device28/test_review28.py)，全部通过，耗时 0.907 秒。查看器的三个页面均已在 Windows 上切换并直接截取 932 × 589 客户区。这些是**只读核对窗口**，未启用网卡。

[待验顺序](stages.png) · [合成反例](negative.png) · [故障回退](return.png) · [脱敏离线记录](offline.json)

![Windows 只读验收窗口](stages.png)

- 复用 [#34 原程序记录](https://github.com/PT-David/personal-vps/blob/d1bb79a8adf41f86d2b69fc72ffd8ba681924d14/deployments/nat-home-egress/reports/r8.5/README.md)中的 `ordinary.json`、`static-custom.json`，以及 [#35 真实导出](https://github.com/PT-David/personal-vps/blob/b3810b5b486cdd9e46c3a232e350ffbd8c788be7/deployments/nat-home-egress/reports/r8.6/README.md)的 `01-original.json`、`02-update-A.json`。按[固定字节摘要](../../tests/device28/matrix_device28.py)核对，分别保留普通版切换、单条目不支持、A/B 原版及仅 A 更新的基线。无接收端导入结论。
- [检查器](../../tests/device28/review28.py)按工作台单独、PPM 固定双端口、导入后共存的顺序，核对阶段、同次试验及上一份原件摘要。空输入仍为 `origin=none`、`next=workbench`、`accepted=false`。模拟的完整记录也不得推进真机阶段。未来现场资料即使结构完备，仍须独立审核。
- 108 个各自只改变一个条件的**合成反例**均被拒绝，覆盖校验进程误接流量、旧新实例重叠、双监听分属、显式代理冒充接管、缺编号或重复收包、错误出口、DNS 或防护残留、超时与双端口相互影响等。它们只检验记录判定逻辑。Linux 另从回下载的 ZIP 解压复跑，`offline.json` 与 Windows 逐字节一致。

## 尚缺的现场证据

| 顺序 | 负责人和范围 | 需要另交的材料 |
|---|---|---|
| 1 | 授权隔离 Windows 实验负责人 | 确认独立控制台、已演练的还原点、外部看护、受控接收端和直连监测。普通 → 所选组合的原生版 → 普通。记录操作数、开关、选中项、运行字节、单实例先停后起、主次监听及设备归属。区分短时校验进程 |
| 2 | 同一实验负责人 | 普通显式代理对照及不设代理应用的真实接管。逐请求核实同 IP 不同 TLS 名称、HTTP Host、无名称、DNS、IPv4/IPv6、指定/默认/阻断、UDP 443 和独立端口 HTTP/3。依次 VLESS、固定 HY2、跳跃、多出口。有路由记录而无独立协议回执时单列 |
| 3 | 同一实验负责人及独立审核 | 正常退出、权限拒绝、初始化失败、重载失败、异常退出、看护超时。逐项复核设备、地址、双栈路由、DNS、系统代理、WFP、防火墙、防护、普通三文件及绑定。未知归属、重复接管、保护变化、过期副本、端口冲突均须停止 |
| 4 | 上述独立运行通过后，由 PPM 及实验负责人协作 | 先验固定端口 A/B 和无代理 C，再用 [#33 同一文件](https://raw.githubusercontent.com/PT-David/personal-vps/7d2c5c92dd193f70b42a4386f0b0b8f879fc1ab8/deployments/nat-home-egress/tests/handoff33/Workbench-PPM-fixtures-v1.zip)验导入后的组合。检查仅改 A、回退、切工作台、停一个端口、上游失败、停 PPM 时的新旧连接和中间路径。独立进程，不串联，不允许第二个 TUN |

## 复跑与撤回

审核人员在独立目录解压，使用带 Tk 的 Python 3.10+。双击 `open.cmd` 只读查看。也可运行以下命令，不需要网卡权限或节点。无现场记录时最后一条应继续显示待验。

```powershell
python -I -B -X utf8 test_review28.py -v
python -I -B -X utf8 desk28.py --json
python -I -B -X utf8 review28.py
```

**撤回工具**只需关闭窗口、移除新解压的工具目录。程序不装服务，不改客户端。**未来实验故障**先停请求，选回核实过的普通版，重启服务，确认旧核心退出、同一新实例接收主次代理，再关 TUN 开关，对照运行文件和系统基线。残留、归属不明或无法恢复时，立即停止并通过独立控制台还原快照。不要批量结束同名进程或清除无关网络设置。

以 [#6 最新排期](https://github.com/PT-David/personal-vps/issues/6#issuecomment-8255237317) 为准，保留 [#28](https://github.com/PT-David/personal-vps/issues/28) 和 #31 开放。无真实网卡、恢复或共存通过结论。未改 VPS、日用机、用户数据或 PPM 工程，暂不合并、不正式发布。
