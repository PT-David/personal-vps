# 固定 HY2 首轮隔离接管清单

**交给有权限的实验负责人。日用机保持普通版。** 当前缺少获授权的可恢复 Windows 10 x64 环境、独立控制台、已验证的快照还原和外部超时看护，以及网卡外的双栈隔离目标、三路协议接收、DNS 及旁路观测。普通托管 Windows 作业仅支持原程序、普通代理和只读观察。本轮不启动 PPM。

## 最小可执行路径

1. **先演练恢复。** 在获准的隔离网络使用原版 v2rayN 7.25.6 x64、配套 Xray 26.10.10 和同一份 8.7 试用包。验证独立控制台在测试网卡失联时可用，演练外部看护按约定截止时间恢复同一快照。该快照包括工作台、v2rayN 目录、数据库、原三项绑定及副本、网络和系统防护。核实测试流量只能到受控接收端，DNS 也须由隔离实验网络记录和限制。不使用个人凭据或浏览器会话，不访问公众站点。正式模板含固定 DNS 地址。实验网络必须能独立限制并核实原生网卡 DNS、项目 DNS 和上游解析的去向，未确认时停止。
2. **先跑普通对照。** 使用实验方三台独立固定 HY2 服务，分别以 JP、US、TW 作接收标识。核对服务端证书，入口凭据和证书只留实验室。设 TW 默认，在「日常」按顺序保留 UDP 443 阻断、`a.example.org` → JP、`b.example.org` → US，再设 `entry.example.org` 只限第二 mixed → US。`c.example.org` 不设规则。用同一非回环实验地址及可验证证书承载三个站名。先核对测试地址没有命中局域网直连、其他 IP 规则或网卡排除项。命中时应另选已获准的实验地址，并单记原规则的预期结果，不能删除保护。记录连接请求号、预期路径、应用、实际接收标识、网卡和 DNS，禁止自动重试及应用回落。每一项应能在接收端按请求号复核。
3. **先证明确实经过网卡。** 只为固定 HY2 在「组合详情」按需生成 TUN 版，导入为独立 Xray Custom 并分别核对绑定，额外 Socks 端口留空。普通版先点「切换检查 → 记录普通基线」。先做一次拒绝提权的恢复，再从干净快照开始。若实验授权只有受控前缀，只在另行批准的隔离网卡试验记录创建、实际选路、B 到达和清理，保留分项结果。不得改工作台正式模板、放宽保护或把窄前缀当作默认路由通过。
4. **完整接管另跑。** 授权和恢复条件齐全后，按下表逐步记录。全程用同一单调时钟标记操作、客户端进程、Xray 创建与退出、监听和收包。每步核对选中项、运行文件、每个 mixed 的进程和创建时间、网卡、地址、双栈路由、DNS、系统代理、WFP 和防护服务。只记录语法检查和版本查询的用途及起止时间，避免把它们计作处理流量的实例。当前产品采用两条独立绑定，每次只运行一份。另记每次切换的操作数，不将此路径算作同一 ID 切换。保留原始记录在隔离机，仅提交匿名编号和复核结论。每次记录旧实例退出时点和新实例创建时点。恢复选取普通版后再触发重载，恢复实例不能早于这次重载。关闭开关若又产生新实例，创建时点不得早于关闭动作。

| 时点 | 允许执行的动作 | 必须看到的证据 |
| --- | --- | --- |
| 启动前 | 核实原系统基线，检查代理配置 | 无测试监听及原生设备。B 到受控旁路，C 单记代理决策 |
| 普通文件，开关关 | A 明确指定代理。B 不使用显式代理，也不继承系统代理。C 遵循系统代理与 PAC | A 在对应接收端出现。B 应到旁路，不能记作 TW。C 按实际决策记录 |
| 普通文件，开关开 | 暂停业务，确认授权、唯一进程、两份状态及防护。仅在准许的封闭测试范围内做编号对照 | 文件仍无原生入口，工作台明确列出两个方向。未经确认不发请求 |
| 切到配对版并重启服务 | 确认旧实例已退出，唯一新实例拥有全部代理监听和唯一原生设备 | 观察实际目标选路及接口。B 的新连接走预期 HY2 接收端，旁路没有同号数据。A 或 C 走代理不代替 B |
| 切回普通版并重启服务 | 暂停请求，确认普通文件和新实例已加载，随后关闭开关 | 运行文件、端口、网络和防护恢复。再用新的 A、B、C 对照普通记录，复核三份绑定和副本 |
| 退出客户端 | 通过托盘退出，查残留与差异 | 进程、监听、原生设备和临时路由撤销，代理、DNS 与保护符合启动前基线 |

**分流证据。** A 先直接给域名。B 和 A 再对同一 IPv4、IPv6 分别提供可见 TLS 名称、HTTP Host、无名称。可见名称应依次到 JP、US、TW。无名请求只有确已入核且无其他条件命中才能记默认。入口限定分别核实主入口、第二入口、原生入口。另测解析成功和失败、UDP 正对照及 UDP 443（需阻断判定、旁路及接收端的观测窗）、可用时的 HTTP/3。旧连接用同一套接字先收成功回执，切换后记录仍通还是已关闭。新连接使用新编号。上游拒绝时，关联失败和所有重试，查其他出口及旁路。

**立即停止条件。** 权限不明、网卡或进程多于一个、路由缺失、错误接收、意外直连、重复投递、重载失败、超时或观测中断时，先停请求。能确认状态则切回原普通版、重载、关闭 TUN，按表核实。不确定或未恢复就从独立控制台还原快照，失联由外部看护恢复。初始化失败、重载失败、进程意外退出及超时必须各自重置后单独试验。禁止按名称清进程、删除无关网卡或路由、关闭防护。通过后才扩大到 VLESS、跳跃及 #28 的 PPM 共存。

## 现场第一对请求

仅供实验负责人在上表允许发包的阶段使用。先从隔离控制台确认测试网无公共出口、旁路和 DNS 记录可用，且已布置同名的私有站点、测试 CA 和带编号的接收日志。由实验方提供本机主入口 `$LabMixed`、站点 IPv4 `$LabTarget` 和测试证书文件路径 `$LabCA`。先确认地址确属受控范围。A 的名称应由实验侧解析到该地址。实际目标和 DNS 的控制需由实验方确认，命令只检查基本输入。任一条件缺少时不执行。每次只跑一行请求，先核实回执再做下一项。

```powershell
if (-not $LabMixed -or -not $LabTarget -or -not $LabCA) { throw 'Check isolated lab inputs' }
if ($env:ALL_PROXY -or $env:HTTPS_PROXY -or $env:HTTP_PROXY -or $env:NO_PROXY) { throw 'Check proxy environment' }
$LabMixed = [uint16]$LabMixed
if ($LabMixed -eq 0) { throw 'Check the proxy port' }
$addr = [ipaddress]::Parse($LabTarget)
if ($addr.AddressFamily -ne 'InterNetwork' -or [ipaddress]::IsLoopback($addr)) { throw 'Check isolated IPv4' }
if (-not (Test-Path -LiteralPath $LabCA -PathType Leaf)) { throw 'Check lab CA' }
$site = 'a.example.org'
$opts = @('--proto','=https','--cacert',$LabCA,'--max-time','10','--retry','0','--fail','--silent','--show-error')

# A · 交给普通版现有主入口，仅用于代理对照
$idA = [guid]::NewGuid().ToString('N')
curl.exe -q @opts --socks5-hostname "127.0.0.1:$LabMixed" "https://$site/receipt/$idA"
if ($LASTEXITCODE -ne 0) { throw 'Stop and inspect A' }
```

A 的请求号只能在 JP 收到一次。核对成功并确认状态稳定后，再分开执行 B。`--resolve` 保留可见 TLS 名称并固定目标地址，单独排除这一笔的 DNS 差异。需要测 DNS 时另轮执行，不把这里的结果算作 DNS 通过。

```powershell
Find-NetRoute -RemoteIPAddress $LabTarget -ErrorAction Stop
```

核对返回接口和阶段预期。归属不明、目标不受控、查询出错或预期不符时停止，不执行下段。

```powershell
# B · 不继承代理
$idB = [guid]::NewGuid().ToString('N')
curl.exe -q @opts --noproxy '*' --resolve "${site}:443:${LabTarget}" "https://$site/receipt/$idB"
if ($LASTEXITCODE -ne 0) { throw 'Stop and inspect B' }
```

普通版 B 应到隔离旁路。原生阶段须同时看到目标实际选路、对应网卡收包、JP 接收及旁路无同号流量。退回普通版后另取新请求号核实旁路恢复。C 用经确认只遵循实验机系统代理的程序，另查代理决策和接收日志。B 和 C 均不能由显式 SOCKS 结果替代。正式接管、退回、重载失败和中断分别留存操作时点。

## 复核材料

- [原程序和切换顺序](../../client/TUN.md) · [本批运行证据](README.md) · [#28 完整标准](https://github.com/PT-David/personal-vps/issues/28)
- [既有只读采集代码](https://github.com/PT-David/personal-vps/blob/30688281c49b58d288b6e51f419da7e26814c31e/deployments/nat-home-egress/tests/lab28/observe28.ps1)仅供托管作业参考。现场在「切换检查」用[本版系统快照](../../client/network_state.py)做只读比对，原始采集由实验方负责。配置范围和系统前缀均不能证明某个进程实际使用了该路由。现场可用 `Find-NetRoute -RemoteIPAddress $LabTarget` 逐地址核对当前最佳路由，再同实际接口观测交叉检查。
- [#31 原验收记录检查](https://github.com/PT-David/personal-vps/pull/31)只收完整阶段，不可将单组试验补写成全量结果。#28 的 PPM 共存阶段有自己的 A/B/C 编号，单独归档。
