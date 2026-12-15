# CURRENT_TASK｜P3 Windows 双出口手动协议联动与测速验收

2026-12-15（台北时间）｜P0、P1 TCP、P2 固定家宽 VLESS、P2.5 服务端独立家宽 HY2 验收通过，PR #4 已审核合并。[P2.5 报告](reports/P2.5.md) 证据：CS 独立 UDP 转发 → LC 独立 HY2 → 原认证回环 SOCKS5 → HOME VLESS，真实公网入口 HTTPS/IP、UDP DNS/NTP、认证及 TLS pin 负例、新服务恢复及旧节点回归通过。用户已导入第四节点并切换为活动节点，但其 v2rayN 下载速度列反复显示“测试中”，延迟列曾为 76 ms；用户未明确报告该节点本地出口 IP 或持续下载结果。P2.5 仅通过服务端，不标 Windows 验收完成。当前不重新部署服务器或 HOME UDP，不修改原服务、端口、认证、TLS 校验、防火墙。用户主动指示 Codex 执行时按下述顺序；P3 工具模板可离线并行准备，生产变更须另审。公开仓库继续严格脱敏。

### 2026-12-15 补充：Windows 实测与原生 GUI 路由

- 用户本地 SOCKS5 下载 Cloudflare 1 MB：HTTP 200、完整 1,000,000 B、2.110793 s、473755 B/s（约 3.79 Mbps）。若选中家宽 HY2 并实际命中该出站，即说明此路径下载成功；本次未附实际出口 IP/出站日志。GUI 根因、持续吞吐待查；不因显示“测试中”阻断本地分流实验。
- 已核对 7.25.6 源码：[编辑界面](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/v2rayN/Views/RoutingRuleDetailsWindow.xaml) 可选择节点，[生成路由](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayRoutingService.cs) 将节点备注解析成额外出站。P3B 首选原生 GUI：复制当前规则集，活动普通节点为 LC，指定中立测试域名走 HOME HY2，验证两个实际出口；固定出口时切回旧规则集。仅为出口分流不必升级或完整自定义配置；协议主备另验。
- 风险：7.25.6 具名节点缺失或类型不支持时会在生成配置时回退到 proxy，非 fail-closed。规则名称稳定唯一，测试改名/删除/更新等负例；不得宣称敏感站故障关闭已验收。两个手动协议模式需验证无跨出口降级及本地 DNS/TUN 安全，保留旧规则和固定节点。

- 用户确认 Windows 原生路由基础双出口已生效：普通 curl 对 ip-api.com 返回 LC（AS38042），ipinfo.io 返回 HOME（AS3462）。不记录实际 IP；协议/日志/DNS、故障与自动主备仍待验证。建议继续采用 Windows 唯一网站规则源，LC 按身份或独立服务固定转发，不新增重复域名名单；服务端域名分流并非当前必要任务。

## P3A｜定位第四线路测速异常（先验证真实使用）

1. 用户 Windows 当前选中「CS→家宽｜HY2」，保留原代理模式，核对 v2rayN 实际版本、所用核心版本、TUN/系统代理、混合 SOCKS5 端口及新节点已导入的固定证书 SHA256 字段是否存在/跳过证书验证关闭（不要公开指纹或凭证）。用走代理的浏览器或显式本地 SOCKS5 请求 ipify/Cloudflare trace 比较同期家宽 VLESS；再比较同一中立测速下载 URL 的 HTTP 状态、收到字节、用时、速度、退出码。可从 1 MB 起、再 5 MB，设置 30–60 秒总超时，单节点顺序测，避免并发大流量。保持用户现有网络保护，不要求关闭 TUN/防火墙；如命中本地直连规则则测试无效，核对日志中出站与实际 IP。例：curl.exe --socks5-hostname 127.0.0.1:实际混合端口 --max-time 45 -sS -o NUL -w "HTTP=%{http_code} bytes=%{size_download} time=%{time_total} speed=%{speed_download}\n" "https://speed.cloudflare.com/__down?bytes=5000000"。另用原配置的测速 URL 小流量/限制时间测试；如失败贴脱敏日志、版本和测速超时设置，不提交完整运行配置。
2. Codex 复用 P0 安全 SSH，在 LC 独立临时回环客户端经真实 CS 入口，对家宽 HY2 与家宽 VLESS 做完全相同的小文件 HTTPS 下载，普通 HY2/VLESS 作对照；每条 1 MB、5 MB 各 1–3 次，记录 HTTP 状态、实际字节、总时间、平均速度、超时和出口。核对精确用户实际测速 URL（若未知先用 Cloudflare 5 MB，再申请用户提供 URL；不要猜测是默认地址）。检查新增 CS/LC 服务状态、轻载资源、受限日志、Tailscale 直连/DERP 路径、应用会话及 UDP 往返，失败时与回环/LC→HOME 隔离对照。禁止大规模测速、修改旧配置、关闭安全策略或随意调 MTU/拥塞参数。所有远程临时进程/凭证清理。
3. 源码依据：v2rayN 7.25.6 SpeedtestService.cs 的 RunMixedTestAsync / DoSpeedTest 与 DownloadService.cs（https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/SpeedtestService.cs）：测速另启动临时核心、使用本地 SOCKS5，先真连接再下载配置 URL，设置独立超时；异常/取消可能只记日志未填最终显示。不要据此断言本用户一定是 UI bug；当前版本未知。用户侧实际正常下载而 GUI 卡住，优先定位测速 URL、超时、临时核心日志/TUN 路径，受控重测；若两端真实下载均失败则继续定位链路，不改无证据配置。若实际速度稳定且只有 GUI 状态问题，允许 P3B 继续，不依赖 GUI 的测速显示作为健康探测唯一依据。若 Windows 新节点本体失败，先保留固定家宽 VLESS，将 HY2 模式标为待修，报告可复现原因。审查任何修复提议后再修改生产配置。

## P3B｜Windows 双出口手动协议联动（最新用户决定，替代旧自动主备）

- 用户明确不再需要自动 HY2/VLESS 主备，故障时手动切换即可。保留四类固定节点及原路由；智能模式应由一次操作同时切换 LC 与 HOME 第一段协议（HY2 或 VLESS），不切换出口、不维护服务器域名名单；LC→HOME 固定 VLESS。
- 7.25.6 活动节点和默认路由规则集独立，具名节点不会随活动节点协议自动改变（ProfilesViewModel.cs、StatusBarViewModel.cs、CoreConfigContextBuilder.cs）。先验证原生两套路由模式，所有普通代理规则和最终规则明确指向相应 LC 节点，家宽指向同协议 HOME 节点；核查 DNS/控制面默认出站，不得主界面保留 HY2 时 DNS 仍依赖失效 HY2。若无法完整单操作切换，明确限制，再评估两个本地完整组合节点（智能分流 HY2/VLESS）共享单一网站名单。Xray 支持外部 Geosite 格式域名文件 ext:file:tag（https://xtls.github.io/config/routing.html），不是直接读 txt；可从唯一可读名单生成。无需升级，不直接修改生成中的运行 JSON。 
- 保留用户既有直连、阻断、DNS/TUN/IPv4/IPv6 等策略；两模式共同规则源，匹配域名/进程语义、必要控制面例外、家宽域名优先级，默认 LC。具名节点不存在/改名/更新等场景不得无提示回退 proxy；无法安全实现则如实报告，不承诺 fail-closed。测试两个测试域名、两出口真实 IP、两模式真实协议、并发、切换前后新旧连接、DNS/IPv6、核心重载期间防漏、家宽链路失效拒绝及原节点回归。
- Codex 首先离线设计与备份/回退说明及脱敏模板，按实际客户端版本复核；真实节点凭证只在用户私有本地复用，不进 Git。Windows 由用户实际操作验证，不将云端测试冒充 Windows 实测。交付单一名单和手动模式切换说明，不做自动健康探测、自动故障切换或服务端网站策略。

## P3C｜可选 HY2 端口跳跃（以后另行授权，现阶段仅规划）

- 用户希望选择固定 HY2 时完全不跳、选择独立跳跃节点/组合模式时才跳。7.25.6 节点支持跳跃端口范围及间隔，Ports 字段为空不生成 udpHop；源码 V2rayOutboundService.cs / Hysteria2Fmt.cs。官方 https://v2.hysteria.network/docs/advanced/Port-Hopping/；同版有 Xray 端口跳跃不生效报告 https://github.com/2dust/v2rayN/issues/10468，需实测实际版本，不能仅看 GUI。
- CS 是公网 UDP 入口；先确认供应商映射、可用端口和防火墙，普通与家宽分别使用不重叠的小范围转发至各自既有 LC HY2 私网服务，严禁混淆出口、影响固定监听或增加 HOME UDP 入站。保留固定端口和认证/TLS pin；暂不实际修改。另行授权后先小范围隔离验证公网多端口、连续流量跨跳跃、Nginx 转发会话稳定性、实际目的端口抓包、多窗口出口和原固定节点回归。无实际跳跃证据不得标通过；全 UDP 或 IP 故障不靠跳端口解决，保留 VLESS 模式。
- P3 报告区分实测/建议/未验证；P3C 不因用户讨论未来功能就自行打开端口。

## P4｜后续验收与寿命维护

真实动态 IP 变化后解析/恢复、冷启动自启（单独安排维护窗口）、长期轻载性能与防泄漏、各出口故障演练。新 HY2 自签叶证书固定 SHA256，2028-01-15 UTC 到期，2027-12-15 UTC 前安排轮换；更换证书需同步更新固定节点及 HY2 组合模式的 pin（不得跳过认证）。HOME 续费状态/到期风险在用户控制台确认。P4 完成前不承诺全面稳定性。
