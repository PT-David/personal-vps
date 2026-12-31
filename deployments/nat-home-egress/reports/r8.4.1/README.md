# 修订 8.4.1 · 普通保存与待核对的 TUN 版

**普通版可先保存和恢复。** [Work 的 20 组对照](https://github.com/PT-David/personal-vps/pull/30#issuecomment-8255224571)在旧包复现 11 组可预览、9 组被拦。修复包 20 组均完成普通保存和重开。原先失败的 9 组保留旧 TUN 文件，**没有**把这些文件判定为符合当前设置。

[Windows 试用 ZIP](https://raw.githubusercontent.com/PT-David/personal-vps/09b46425dd817b8ce37b277b5ea0d3158967a438/deployments/nat-home-egress/client/trials/Workbench-r8.4.1.zip) · [Windows 保存与升级](https://github.com/PT-David/personal-vps/actions/runs/52975599413/job/164021938725) · [Windows 完整回归](https://github.com/PT-David/personal-vps/actions/runs/52975599416/job/164021938707) · [入口模板比对](https://github.com/PT-David/personal-vps/actions/runs/52975599413/job/164021939086) · [操作说明](../../client/TUN.md)

| 交付项 | 记录 |
|---|---|
| 起点 | 直接续交 [#30](https://github.com/PT-David/personal-vps/pull/30)，8.4 复审提交 `55f4aae7a0aaa24df67a2d976f39fcef0f950f04` |
| 修复与试用包 | [`09b46425dd817b8ce37b277b5ea0d3158967a438`](https://github.com/PT-David/personal-vps/commit/09b46425dd817b8ce37b277b5ea0d3158967a438) · `Workbench-r8.4.1.zip` · 102 项，944310 字节 |
| SHA-256 | `5cd7b2a9fa958f289c8a5acb9549c5e856b33a0a9d0de878d745733079252b81`。已回下载并逐字节核对固定包、白名单文件和 CRC |
| 运行环境 | Windows Server 2022 托管机，官方 v2rayN 7.25.6 x64、配套 Xray 26.10.10。实际系统 96 DPI，两档 Tk 缩放。没有操作用户电脑、真实网卡或生产配置 |
| 界面版本 | 窗口标题显示 8.4.1。保留原 8.4 系列页头、带框按钮、字号和操作布局 |

## 如何复核

每格均重新建立合成项目。普通 HY2 已绑定且为活动项，TUN 关闭。插入同一个指向 HOME 的精确域名，先预览，检查文件集合和内容，取消后再确认。**三份普通本地版更新，只勾选普通 HY2 的外部副本。** 重开后核对其他副本、授权和工作区，模拟普通重载后单独检查。旧版仅运行预览。

| TUN 关联项 | 环境不变 | 获得全局 IPv6 | 失去全局 IPv6 | MTU 1400 → 1380 |
|---|---|---|---|---|
| 无关联项 | 保存 | 保存 | 保存 | 保存 |
| 新增预览后取消 | 保存 | 保存 | 保存 | 保存 |
| 已生成未绑定 | 保存 | 保存，TUN 保留旧版 | 保存，TUN 保留旧版 | 保存，TUN 保留旧版 |
| 已绑定 | 保存 | 保存，TUN 保留旧版 | 保存，TUN 保留旧版 | 保存，TUN 保留旧版 |
| 绑定后解除 | 保存 | 保存，TUN 保留旧版 | 保存，TUN 保留旧版 | 保存，TUN 保留旧版 |

[旧版逐格结果](windows/baseline.json) · [逐格保存和重开](windows/matrix.json) · [复现与跨版本脚本](../../tests/review30.py) · [提交断言](../../client/test_save30.py)

**证据边界**　20 格运行在 Windows，使用真实核心的 `version` 与 `run -test`。地址族、程序包身份、普通加载及监听观测采用合成输入。独立的 [WPF 试验](../../tests/win27.py)另用官方 GUI 导入三个普通版和第四个不激活的 TUN 版，核对 GUID 绑定、定向写入、回退与普通重载。两组分开计。

## 从真实 8.4 生成的合成项目升级

以下来自 Windows 运行中的工作台，以未改动的 8.4 ZIP 创建四项绑定、未发布草稿，再用新包打开。变化项是 MTU。预览和重新核对分别取消一次。完成后用同一份完整备份重新打开旧版，检查每份文件、四项授权和原草稿。

| 先选普通 HY2，旧 TUN 不可选 | 重开，保留旧版和原规则号 |
|---|---|
| ![只写普通版](windows/save-ordinary.png) | ![重开](windows/reopened.png) |
| ![组合详情说明原因](windows/hold-reason.png) | ![重新核对](windows/rebuild.png) |

[本地重建后，另行勾选 TUN 副本](windows/only-tun.png)

## 修复范围和失败保护

- 旧版在选外部写入目标前已经全量重建。[入口生成](../../client/compose.py)现在只允许在发布时保留已有派生项的原始内容。普通入口、全局版本、核心语法、节点身份与绑定冲突仍会拦截。首次增加和显式重建不走暂缓路径。
- [本地提交与回退](../../client/publish.py)比较旧项目、预览、草稿、文件、绑定及暂缓条目。保留原始文件、修改时间、规则修订和来源，独立记录原因。清理会保护首次暂缓的来源版本。遇到旧快照还没有这个标记时，本地回退另存同内容的受保护快照，原快照和外部文件不动。
- [组合详情](../../client/variant_ui.py)只给已有派生项增加「重新核对」。先更新并重载对应普通版、关闭 TUN，复核版本、普通监听、入口和保护来源。确认只重建这一份本地配置。已绑定的副本须在「保存并更新」再单独勾选。失效期间不得复制路径、重新绑定、补写或联网比较。只把环境改回去不会清除已保存的待核对标记。
- 另查独立规则集和未发布草稿、授权变化、旧预览、绑定副本被替换、历史清理保护、版本不符、写入中断后恢复、只恢复普通副本及新 MTU 下重建。预览后环境变化时重新计算，不能利用旧授权放行。

## 回归与复跑

- Windows 解压 ZIP 后运行全套单测，337 项全部通过，672.109 秒。其余 WPF、升级、恢复、真实本地接收端和三份普通绑定专项均绿。另一个 Windows 作业的 58 项入口、派生与性能专项有重叠，不累加计数。
- Linux 从提交回下载同一个 ZIP，337 项中 335 通过，2 项 Windows 专属跳过，294.487 秒。使用实际 Linux Xray 26.10.10。逐格结果与 Windows 的两个 JSON 对照一致。
- Windows 作业 `evidence27` 产物 ID `18335180340`，SHA-256 `2301053eab73b584e12573f7ae0b5468654b6854b1bf3067a9808aa9e64974f2`。校验原包后逐文件核对，保留 49 份本批记录。与 8.4 既有图片同摘要的 28 份直接复用相同字节。原始报告和图片保留 Windows 作业版本。

- [原始 Windows 画面对比](visual/comparison.json) · [成对图片和命中记录](visual/) · [比对脚本](../../tests/visual27.py)。8.2 与 8.4.1 在 100% 和 150% 共 18 对，控件、布局和状态匹配。两对图片逐像素相同，16 对仅页头版本数字不同，各差 72 像素，范围 x=225–234、y=22–31。 150% 为 Tk 缩放，未覆盖原生多显示器 DPI 切换。
- 对照原版 ServiceLib，普通 768 组、原生 768 组的入口和保护顺序均相同。上游编译仍报告 YamlDotNet 18.1.0 的 NU1903 警告，验证不解析 YAML，此依赖不随试用包分发。
- Windows 只在全新托管临时环境复跑[专项](../../../../.github/workflows/workbench-native.yml)与[完整作业](../../../../.github/workflows/p3d-windows.yml)。隔离 Linux 可将 `P3_CORE` 指到对应 Linux 26.10.10，在 `client` 运行 `xvfb-run -a python3 -B -m unittest -v test_save30`。不需要连接用户客户端。Windows 证据文件摘要见 [SHA256SUMS](SHA256SUMS)。

## 升级与回退

1. 退出工作台和 v2rayN，备份 `%LOCALAPPDATA%\VPS-P3D2`、v2rayN 程序、数据目录和全部 Custom。完整解压到新目录运行 `start.cmd`。原三条普通组合无需重绑、无需增加第四项。
2. 日用继续保持普通版。只需修订规则时按原操作保存。若看到「TUN 待核对」，可暂时保留，无需解绑或删除。活动副本更新后在 v2rayN 重启服务，再核对当前节点。
3. 降级前先确认普通版已恢复，退出两程序并整套恢复同一时点的备份。旧版没有暂缓语义，勿让旧程序直接写入新项目。

本批只修保存隔离。单核心切换另见 #32，真实网卡、UAC、恢复与共存仍待 #28。未合并、未正式发布。
