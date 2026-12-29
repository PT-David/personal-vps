# 智能节点工作台 · 修订 8.1 试用验收

[下载 Windows ZIP](https://raw.githubusercontent.com/PT-David/personal-vps/e645987a8b52e05a83383991168a9c1a88a72151/deployments/nat-home-egress/client/trials/Workbench-r8.1.zip)　[Windows 回归记录](https://github.com/PT-David/personal-vps/actions/runs/52594948384/job/162745781262)　[工单 #22](https://github.com/PT-David/personal-vps/issues/22)　[修订 8 复审](https://github.com/PT-David/personal-vps/pull/21#issuecomment-8194987279)

**核心留空时，可以直接从节点库添加使用 Xray 的固定 HY2。** 选中节点，按实际出口分组，点「确认添加」。不必清空传输字段、修改数据库或变更全局核心。分组不会改变线路所在地。已绑定的智能节点继续由用户在 v2rayN 手动切换。

| 核对项 | 记录 |
|---|---|
| 已审核基线 | [b22df0447f96a13721b19bd59825541a3bc50a05](https://github.com/PT-David/personal-vps/commit/b22df0447f96a13721b19bd59825541a3bc50a05) |
| 核心与传输适配、官方编辑窗口测试 | [90ea4d11d71c618b3cb65d5d6244e78fc5026958](https://github.com/PT-David/personal-vps/commit/90ea4d11d71c618b3cb65d5d6244e78fc5026958) |
| 确认前复读、双版本复现和试用包 | [e645987a8b52e05a83383991168a9c1a88a72151](https://github.com/PT-David/personal-vps/commit/e645987a8b52e05a83383991168a9c1a88a72151) |
| 下载件 | `Workbench-r8.1.zip`，878,966 字节，89 个文件，GitHub 回下载、CRC 和逐文件核对通过 |
| SHA-256 | `3d5cf378024dab26a1ba69858f0a326316e1517c01c3194ec80e0560964628ca` |
| 适用范围 | Windows、带 Tk 的 Python 3.10+、v2rayN 7.25.6、Xray 26.10.10 / 701af60 |

## 在隔离 Windows 上看到的结果

[![官方编辑器保存后仍留空，工作台添加成功](examples/r8.1/win-added.png)](examples/r8.1/win-added.png)

| 节点指定 sing-box | 留空且 HY2 协议设置重复 |
|---|---|
| [![已有明确的其他核心](examples/r8.1/win-other.png)](examples/r8.1/win-other.png) | [![不能安全判断](examples/r8.1/win-unknown.png)](examples/r8.1/win-unknown.png) |

仅截取解压后工作台的合成窗口。第三张在官方客户端退出后注入重复的合成配置，核对工作台拒绝行为。三张均来自上述作业的 `workbench-r81-ui`，归档摘要为 `b555eec7f328c9b255759a8181b66721120816f72326621f8803fcc113271bed`。

## 复现与判定

[同一脚本](replay22.py) 分别加载两个已校验的 ZIP。固定 HY2 记录带有两项未使用的文本传输选项，结构版本为 4，协议设置选择 Xray。对照只在一次性 SQLite 中改变这一行的核心。

| 运行版本 | 节点核心 | 草稿提交 | 结果 |
|---|---|---:|---|
| 修订 8 | 留空 | 0 | 原提示要求核对 TransportExtra 和节点核心 |
| 修订 8 | 指定 Xray | 1 | 成功 |
| 修订 8.1 | 留空 | 1 | 成功，出站与显式选择相同 |

三次运行均比对合成客户端目录全部文件，原节点、路由、活动项和自定义副本不变。另在确认期间改变节点或把整数设置换成同值小数，均阻止过期草稿写入。

1. [AppManager](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Manager/AppManager.cs#L666-L675) 与 [CoreStart](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Manager/CoreManager.cs#L179-L188) 先使用该节点指定的核心。数据库有 CoreType 列且为 NULL 时查找协议 7 的选项。合法设置未配置 HY2 时才默认使用 Xray。当前活动的 Custom 不参与判断。重复 HY2 项即使相同也停止，避免依赖顺序。
2. [配置读写](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Handler/ConfigHandler.cs#L205-L217) 与 [JSON 选项](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Common/JsonUtils.cs#L6-L39) 区分缺列、空值和类型错误。合法[内部分享](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Handler/Fmt/InnerFmt.cs#L226-L281) 可能省略空属性，只有该入口按留空恢复。标准分享缺少完整掩码时需唯一匹配本地身份、证书和有效核心。独立快照保留原有语义。
3. [Windows 实测](native22.py) 通过官方编辑窗口修改合成备注并保存，退出后重开，确认同一行仍为 NULL 且两项文本非空。五次启动涵盖继承、默认、显式 Xray 覆盖协议级 sing-box。逐项比对真实 Xray 出站的认证、TLS 固定值、掩码与传输。[HY2 分支](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayOutboundService.cs#L258-L315) 选用 hysteria，运行文件没有激活 gRPC 或 XHTTP。
4. [节点校验](../client/test_core22.py) 覆盖单项、双项和无残留。只识别两个文本选项，以及经核实的[官方编辑器](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/ViewModels/AddServerViewModel.cs#L301-L345)隐藏控件完整默认组合。非字符串、未知有效选项、证书/身份异常、重复来源或跨出口同一身份继续阻止。数字和布尔值不会作为空字段略过。脱敏报告仅输出预定义字段状态、核心名称及选择依据。
5. [来源与副本回归](../client/test_sources19.py) 覆盖批量失败、空分组、替换确认、两套草稿、共享规则和三份绑定。修改全局核心时只标记引用该继承节点的组合。已加载的其他组合能独立核对。正常发布仍复查全部实际引用，禁止静默改写。未引用集可单独删除。[带宽实测](native19.py) 只更新继承全局带宽变化的那份副本。

## 可复跑检查

- Windows 2022 从官方发行包核实版本，中文路径解压并运行 `start.cmd --smoke`。已通过官方 WPF 保存与重开、三种核心路径、三类窗口、双版本重放和从旧 ZIP 恢复。该作业还从同一解压件执行完整 272 项测试及历次验收脚本，逐项结果见上方链接和本次 PR。
- [离线核心组合核对](matrix22.py) 禁止连接、解析和外部进程。全部 15 种核心和留空状态分别作为节点值与协议值，配合 4 种传输选项，共 1,024 种情形。72 种按预期使用 Xray，其余 952 种明确阻止。另验证重复来源、跨出口同一身份、重复别名三种冲突的具体原因，逐项检查没有部分写入。
- Linux 从同一 ZIP 用 Python 3.13.5、Tk 8.6.16 运行 272 项，270 项通过，另两项为 Windows 目录联接和 Win32 权限测试。另用两种窗口环境、两个光标位置核对焦点 12 次，离线检索 137 个词、21 张配图。四出口测试覆盖 5,632 种出口和默认值组合、144 组排列、576 个遮挡修复、240 个前置条件。专项由真实 Xray 和本地接收端执行，包含 36 次旧规则核对、50 次多出口分流和 77 次观察。各组有重叠。
- 另测 Python 3.10.22 和 Tk 9.0.4。初次运行的 Linux 虚拟显示器没有 Tk 9 可用的中文字体，中文测宽为 0，导致三项长名称展示和一项按钮宽度检查失败。旧包也复现。仅为临时 Xvfb 加入文泉驿点阵字体后，四项全部通过。未修改界面断言或安全检查。
- [升级与恢复](upgrade19.py) 从实际修订 8 ZIP 建立三份绑定、两份草稿。首次打开不写入。A 先写一份再补写另一份，保留 B 的活动项、授权、草稿和撤销。恢复完整备份后旧版逐字节一致。另回归修订 6.1 与 7 的试用包。

在 `deployments/nat-home-egress/client` 运行。Linux 需有 Tk、中文字体、Xvfb、xauth 和已核实的 `P3_CORE`。官方 WPF 的自动操作受隔离 CI 条件限制，参见[测试定义](../../../.github/workflows/p3d-windows.yml)。

```sh
scratch=$(mktemp -d)
python3 -B ../tests/bundle.py --extract-test "$scratch/试用"
xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' python3 -I -B -X utf8 ../tests/replay22.py
(cd "$scratch/试用" && xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' python3 -B -X utf8 -m unittest -v)
xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' python3 -B -X utf8 ../tests/upgrade19.py r8
python3 -I -B -X utf8 ../tests/matrix19.py trials/Workbench-r8.1.zip
python3 -I -B -X utf8 ../tests/matrix22.py trials/Workbench-r8.1.zip
```

## 个人试用、回退和待验

1. 关闭旧工作台，保留原程序，在私密位置备份整个 `%LOCALAPPDATA%\VPS-P3D2` 和 v2rayN 的自定义文件。用 `Get-FileHash .\Workbench-r8.1.zip -Algorithm SHA256` 核对下载件，完整解压到新目录，双击 `start.cmd`。不同时运行两个版本。
2. 核对原节点、规则集、绑定与草稿。无需重绑。只想验证添加时，在节点库分组后确认即可，先不更新副本。如需回退，退出并另存现状，恢复与旧版对应的完整备份和程序。已经修改的外部副本需单独按备份恢复并在 v2rayN 手动重载。
3. **仍需本机确认**　用户原节点实际指定或继承的核心、实际安装与数据目录、真实订阅内容及公网连通均未知。若仍被阻止，可查看详情并只提供脱敏诊断。无需提供节点分享、完整配置或数据库。
4. 本项未运行真实 TUN、未接入用户上游，未改用户客户端、系统网络、VPS 或 PPM。入站与嗅探另交 #23。保留 Work 独立复验，不合并、不正式发布。
