# P3D · Windows 独立工具与证书盘点

> 历史记录。以下为已被替代的 2.0 交付，用户实测未通过。请使用 [当前指南](../client/README.md)，无需旧校验码或取参步骤。

2026-12-15｜[审核要求](https://github.com/PT-David/personal-vps/pull/5#issuecomment-7732564890) · [六节点补充](https://github.com/PT-David/personal-vps/pull/5#issuecomment-7733060811) · [执行确认](https://github.com/PT-David/personal-vps/pull/5#issuecomment-7733391351)

**新版已经通过 Windows CI 和云端双出口复测，用户 Windows 实机验收待完成。** 本轮只更新原 PR 中的独立工具、使用与接口说明、报告和限定本分支的 CI。生产服务、认证、证书、监听、固定与跳跃端口、路由、防火墙均未更改，未进入 P4。

[新版 ZIP](../P3D2-Windows.zip) · [首次设置及验证](../client/README.md) · [可复用接口和 JSON](../client/API.md) · [Windows 运行记录](https://github.com/PT-David/personal-vps/actions/runs/49541773368)

## 用户问题与实现

上版中文 CMD 菜单在用户 Windows 出现乱码，部分菜单行被当成命令。未取得用户机器上的唯一根因。新版撤下旧包，改为纯 ASCII、CRLF 启动器和中文 Tkinter 界面。无需修改系统编码或申请管理员权限。首页为同步、打开导入、验证、恢复。预览和诊断在高级区。没有新增监控、自动切换、常驻程序或其他项目依赖。

1. [读取层](../client/sources.py) 查找运行进程与常见目录。用户确认主本及六个角色，保存条目标识和备注。SQLite 使用只读 URI、query_only 和只读事务。仅同步时要求指定主本为唯一活动集、普通固定 HY2 为活动节点。核对规则数、顺序、动态标签、域名策略、TUN 和原生运行文件。发布前再读一次，输入发生变化即停止。
2. [原生规则上下文](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Handler/Builder/CoreConfigContextBuilder.cs) 读取活动主本并解析具名节点。[路由生成](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayRoutingService.cs) 将它们加入出站。向导仅提供缺少的引用供用户手动追加，使用保留域名及仅路由类型，不必来回切换六次或导出五份私有配置。[完整导出](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/ViewModels/ProfilesViewModel.cs) 仍依赖活动规则和当时上下文，旧导出无法证明当下 TUN、DNS 和各出站一致，故保留同步前切回原生的步骤。已导入组合日常不要求主本活动。
3. [生成层](../client/compose.py) 逐一核对六个出站。依据用户明确选择的角色，以任一固定家宽备注表示 HOME，普通固定备注和 proxy 表示 LC。规则不能要求锁定特定协议。拒绝把非取参业务规则绑定到跳跃节点。保留 direct、block、DNS、TUN、路由顺序及其他已验证控制项。两首段手动联动，家宽第二段固定 VLESS。没有跨出口故障回退。
4. 每个出站从原生有效配置单独复制，只替换组合内标签。独立私有校验码绑定两组 HY2 的认证、证书、入口与精确端口集合，同时绑定两条 VLESS 身份和 REALITY 参数。未把服务端材料硬编码进包。核对两组不重叠，每组仍为四个原端口，固定模式拒绝跳跃。原生 [Finalmask 覆盖行为](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayOutboundService.cs) 保持原样。测试改变单条节点拥塞及跳跃间隔，只有对应组合变化。
5. [发布层](../client/publish.py) 逐份执行真实核心配置检查，再原子切换工具自己的版本指针。校验失败保留上版。v2rayN [导入](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Handler/ConfigHandler.cs) 和[加载](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Handler/CoreConfigHandler.cs) 均使用副本。同步和恢复都要重新导入、选择并等待实际加载。保留原规则、节点及旧副本可独立退回。
6. [验证层](../client/verify_windows.py) 在原生主本下记录两站不同 IPv4 的短时对照，核对运行文件、本地监听进程和配置稳定性。每次手动选择组合后并发验证两站，只返回预期和观测类别。IP、访问凭据和完整配置均不进入验证 JSON。运行文件匹配不能证明特定连接的内部协议，须核对出站日志。

## 测试证据

| 环境 | 实测内容 | 结果及边界 |
| --- | --- | --- |
| [Windows Server 2022](https://github.com/PT-David/personal-vps/actions/runs/49541773368/job/152532569816) | 提交 d04794e。解压交付 ZIP 至中文带空格目录，经 start.cmd --smoke 启动，打开中文控件、向导、首页和高级区。下载官方 7.25.6 Windows x64 发行包并比对固定 SHA-256。检查可执行文件版本、真实 Xray 26.10.10 / 701af60 的三份配置语法、仅回环阻断实例的端口归属 | 16 项通过，0 跳过。v2rayN 数据库、规则和联网回包使用合成数据。未启动用户的 v2rayN，未验用户桌面 |
| Linux 离线 | 从 ZIP 解压，核对源文件逐字节一致。虚拟显示环境打开界面、检查布局，在同提交 Linux Xray 上验证三组合语法 | 15 项通过，仅 Windows 进程集成测试跳过。语法检查不代表网络成功 |
| 合成数据回归 | 主本增改、删除、禁用、重排、精确出站、读后输入变化、选错主本、缺失或同名节点、证书和入口不一致、范围漂移、固定夹带跳跃、配置校验失败、备份损坏、版本回退、混淆出口及脱敏 | 失败不发布，原数据库和运行文件保持不变。两条 VLESS 即使本地档案及运行文件一起被换成其他身份也被拒绝 |
| LC 实际网络 | 原生等价基准和三个新生成组合，分别对两个无登录站点并发请求。合成 GUI 数据结合现有实际出站参数，使用 LC 原有 Linux Xray 26.10.21 临时客户端，配置由标准输入提供，临时回环有认证 | 两次复测通过，第二次含六节点绑定。无新增文件或服务，临时监听关闭，原进程及重启计数未变化 |

本轮实际出口对照来自同期 LC 直出与原家宽认证回环。下表为最后一轮，真实 CS 入口和 TLS 校验保持开启。

| 选择 | ipv4.icanhazip.com | api.ipify.org | 第一段配置 |
| --- | --- | --- | --- |
| 原生等价基准 | LC | HOME | 固定 HY2 双出站 |
| HY2 | LC | HOME | 两个独立固定 HY2 |
| VLESS | LC | HOME | 两个独立 VLESS |
| HY2-hop | LC | HOME | 两个独立跳跃 HY2 |

仅短请求核对出口。[P3C 连续会话](P3C.md) 是此前同提交 Linux Xray 双端统计的依据。此次没有重新抓包，未以出口测试替代跳跃证明。未故障注入生产服务。

## LC HY2 证书盘点

只读核对两个运行单元、两个实际 Hysteria 进程、监听归属、运行进程引用的配置、systemd 运行凭据和磁盘证书。两者均为自签 ECDSA P-256，签名验证通过。两套证书不同，固定与跳跃在同一组内共用后端和证书。未读取或导出 TLS 私钥。

| 后端与关联配置 | 类型 | 起始 UTC | 到期 UTC | 建议最迟开始准备 |
| --- | --- | --- | --- | --- |
| 普通 HY2 的固定、跳跃及两个 HY2 组合的 LC 出站 | 自签，Basic Constraints 标记 CA 为真，实际作为对端服务证书 | 2026-11-27 12:25:54 | 2027-11-27 12:25:54 | 2027-10-28 UTC |
| 家宽 HY2 的固定、跳跃及两个 HY2 组合的 HOME 出站 | 自签服务叶证书，CA 为假 | 2026-12-14 18:24:04 | 2028-01-15 18:34:04 | 2027-12-15 UTC |

- 两组配置使用静态证书，没有内建 ACME 配置。所查 systemd 服务、定时器和系统 cron 未发现匹配的轮换任务，外部安排未知。当前两组有效期均超过 30 天。[P2.5 启动检查](../templates/p25-preflight.py) 与部署文件一致，家宽启动前检查剩余有效期，已过期拒绝启动，剩余 30 天以内只告警。它不定期唤醒，也不会续期。普通服务未发现同类前置检查。
- 本次真实 Xray 客户端使用服务证书 SHA-256 固定。P3C 已测错误 pin 拒绝。Windows 原节点的信任内容未实际读取，截图仅能确认跳过验证关闭。[v2rayN 构造 TLS](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayOutboundService.cs) 优先使用 PEM，存在时不会用指纹替代。工具检查实际固定证书或唯一受限 PEM 与服务端摘要一致，拒绝跳过验证。[Xray 固定证书校验](https://github.com/XTLS/Xray-core/blob/701af60772cda123492f86e383e1fdba066614a9/transport/internet/tls/config.go) 对匹配的叶证书直接返回，不能依赖常规系统根验证发现临期，也不要指望跳过普通验证能忽略已有 pin。

### 后续换证建议，仅供审核

1. 在表中日期前安排独立窗口。先保护性备份旧证书、私钥、服务配置、客户端六节点与组合。记录原备注、标识、角色、绑定、非证书参数、拥塞和间隔。核对旧材料仍有效且未泄露。
2. 在隔离环境用新证书及对应私钥验证服务名、密钥匹配、有效期、新 pin 正例和错误 pin 负例，先演练两组各自的固定与跳跃客户端。只轮换目标组。不要仅为延长当前有效期提前换证。
3. 维护窗口内保留已验证的 VLESS 备用，按组切换服务端材料。原节点优先在 GUI 原位仅更新固定指纹。若实际信任为 PEM，须更新真实生效的证书。保持其它字段和内部 ID 不变。获取新校验码，重新生成、导入及检查两个 HY2 组合，复测固定、连续跳跃和双出口。VLESS 组合协议不变。备选新链接不自动继承本地修改。
4. 失败时仅当旧证书仍有效且未泄露，才恢复该组原证书和配对私钥，同步恢复旧信任、旧校验码和旧组合。否则留在 VLESS，待新材料校验通过。禁止降低校验。此次没有执行轮换或安排常驻任务。

## 用户验收门槛

按[一次性清单](../client/README.md)完成实际主本与六节点读取、原生基准、三次导入加载、出口及日志、规则增改同步和回退。固定节点作对照，同一长连接中至少两次目标 UDP 目的端口变化才计跳跃。只在另行约定的限时窗口观察该测试流。还要实测 Windows TUN、DNS、IPv6 和切换期防漏。只反馈脱敏结果。PR 保持开放，等待用户测试和 ChatGPT 审核。
