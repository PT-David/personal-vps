# CURRENT_TASK｜P3 Windows 双出口自动分流与测速前置验收

2026-12-15（台北时间）｜P0、P1 TCP、P2 固定家宽 VLESS、P2.5 服务端独立家宽 HY2 验收通过，PR #4 已审核合并。[P2.5 报告](reports/P2.5.md) 证据：CS 独立 UDP 转发 → LC 独立 HY2 → 原认证回环 SOCKS5 → HOME VLESS，真实公网入口 HTTPS/IP、UDP DNS/NTP、认证及 TLS pin 负例、新服务恢复及旧节点回归通过。用户已导入第四节点并切换为活动节点，但其 v2rayN 下载速度列反复显示“测试中”，延迟列曾为 76 ms；用户未明确报告该节点本地出口 IP 或持续下载结果。P2.5 仅通过服务端，不标 Windows 验收完成。当前不重新部署服务器或 HOME UDP，不修改原服务、端口、认证、TLS 校验、防火墙。用户主动指示 Codex 执行时按下述顺序；P3 工具模板可离线并行准备，生产变更须另审。公开仓库继续严格脱敏。

### 2026-12-15 补充：Windows 实测与原生 GUI 路由

- 用户本地 SOCKS5 下载 Cloudflare 1 MB：HTTP 200、完整 1,000,000 B、2.110793 s、473755 B/s（约 3.79 Mbps）。若选中家宽 HY2 并实际命中该出站，即说明此路径下载成功；本次未附实际出口 IP/出站日志。GUI 根因、持续吞吐待查；不因显示“测试中”阻断本地分流实验。
- 已核对 7.25.6 源码：[编辑界面](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/v2rayN/Views/RoutingRuleDetailsWindow.xaml) 可选择节点，[生成路由](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayRoutingService.cs) 将节点备注解析成额外出站。P3B 首选原生 GUI：复制当前规则集，活动普通节点为 LC，指定中立测试域名走 HOME HY2，验证两个实际出口；固定出口时切回旧规则集。仅为出口分流不必升级或完整自定义配置；协议主备另验。
- 风险：7.25.6 具名节点缺失或类型不支持时会在生成配置时回退到 proxy，非 fail-closed。规则名称稳定唯一，测试改名/删除/更新等负例；不得宣称敏感站故障关闭已验收。自动主备组需验证无跨出口降级及本地 DNS/TUN 安全，保留旧规则和固定节点。

- 用户确认 Windows 原生路由基础双出口已生效：普通 curl 对 ip-api.com 返回 LC（AS38042），ipinfo.io 返回 HOME（AS3462）。不记录实际 IP；协议/日志/DNS、故障与自动主备仍待验证。建议继续采用 Windows 唯一网站规则源，LC 按身份或独立服务固定转发，不新增重复域名名单；服务端域名分流并非当前必要任务。\n\n## P3A｜定位第四线路测速异常（先验证真实使用）

1. 用户 Windows 当前选中「CS→家宽｜HY2」，保留原代理模式，核对 v2rayN 实际版本、所用核心版本、TUN/系统代理、混合 SOCKS5 端口及新节点已导入的固定证书 SHA256 字段是否存在/跳过证书验证关闭（不要公开指纹或凭证）。用走代理的浏览器或显式本地 SOCKS5 请求 ipify/Cloudflare trace 比较同期家宽 VLESS；再比较同一中立测速下载 URL 的 HTTP 状态、收到字节、用时、速度、退出码。可从 1 MB 起、再 5 MB，设置 30–60 秒总超时，单节点顺序测，避免并发大流量。保持用户现有网络保护，不要求关闭 TUN/防火墙；如命中本地直连规则则测试无效，核对日志中出站与实际 IP。例：curl.exe --socks5-hostname 127.0.0.1:实际混合端口 --max-time 45 -sS -o NUL -w "HTTP=%{http_code} bytes=%{size_download} time=%{time_total} speed=%{speed_download}\n" "https://speed.cloudflare.com/__down?bytes=5000000"。另用原配置的测速 URL 小流量/限制时间测试；如失败贴脱敏日志、版本和测速超时设置，不提交完整运行配置。
2. Codex 复用 P0 安全 SSH，在 LC 独立临时回环客户端经真实 CS 入口，对家宽 HY2 与家宽 VLESS 做完全相同的小文件 HTTPS 下载，普通 HY2/VLESS 作对照；每条 1 MB、5 MB 各 1–3 次，记录 HTTP 状态、实际字节、总时间、平均速度、超时和出口。核对精确用户实际测速 URL（若未知先用 Cloudflare 5 MB，再申请用户提供 URL；不要猜测是默认地址）。检查新增 CS/LC 服务状态、轻载资源、受限日志、Tailscale 直连/DERP 路径、应用会话及 UDP 往返，失败时与回环/LC→HOME 隔离对照。禁止大规模测速、修改旧配置、关闭安全策略或随意调 MTU/拥塞参数。所有远程临时进程/凭证清理。
3. 源码依据：v2rayN 7.25.6 SpeedtestService.cs 的 RunMixedTestAsync / DoSpeedTest 与 DownloadService.cs（https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/SpeedtestService.cs）：测速另启动临时核心、使用本地 SOCKS5，先真连接再下载配置 URL，设置独立超时；异常/取消可能只记日志未填最终显示。不要据此断言本用户一定是 UI bug；当前版本未知。用户侧实际正常下载而 GUI 卡住，优先定位测速 URL、超时、临时核心日志/TUN 路径，受控重测；若两端真实下载均失败则继续定位链路，不改无证据配置。若实际速度稳定且只有 GUI 状态问题，允许 P3B 继续，不依赖 GUI 的测速显示作为健康探测唯一依据。若 Windows 新节点本体失败，先保留固定家宽 VLESS、将 HY2 从自动组暂时排除，报告可复现原因。审查任何修复提议后再修改生产配置。

## P3B｜本地一个额外自动组合，保留固定节点

用户在 Windows 保持已导入的四类固定节点不变（其他现有节点也不删除），建立额外自动组合配置。若 P3A 证明家宽 HY2 暂时不可用，家宽组仅先用 VLESS 并明确降级，不把备用组标为通过。
- 先获得用户实际 v2rayN/Xray 版本、TUN/系统代理方式以及脱敏当前规则导出（仅需要结构，节点凭证在用户本机读取，不提交仓库）。已知用户此前 v2rayN 7.25.6 / Xray 26.10.10 原生 TUN；现版本未知。官方 8.0.5 发布记录含 CustomOutbound 多出站（https://github.com/2dust/v2rayN/releases/tag/8.0.5），不意味着旧版 GUI 或严格主备已兼容；不强制升级，优先保留现有版本并验证 GUI 或独立自定义配置导入。必要时使用可逆的便携副本测试版本，不覆盖现有程序/配置。保留原规则和固定节点，禁止修改生成 JSON 作为持久方案。 
- 本地策略只选出口组：显式安全阻断、必要控制面例外；用户指定家宽网站及关联域名优先于普通/直连规则；保留用户原有明确直连例外，其余代理请求默认 LC。进程/IP/域名各规则的 AND/OR 语义、嗅探、FakeDNS、IPv4/IPv6、浏览器 DoH 和 TUN DNS 劫持分别验证。目标 DNS 请求遵守适当出口和阻断策略，避免 DNS 引导循环，本地真实公网不得意外暴露。确保默认/无匹配/两协议失败均不跨出口或本地直连。
- 主备仅在出口组内。验证 Xray observatory 与 balancerTag：候选 selector 仅匹配该出口 HY2（精确前缀避免误匹配），配合 leastPing 和 fallbackTag 指向同出口 VLESS，作为待验证严格优先方案而非把两协议都交 leastPing 竞速；文档 https://xtls.github.io/en/config/routing.html 和 https://xtls.github.io/en/config/observatory.html。真实实测启动时未知健康、故障检测时间、恢复切回、两协议失败、错误节点、UDP/DNS 故障、单站不可用与探测异常。旧连接不中途无感迁移；健康检查不保证每个目的站可用。若当前版本无法可靠实现，不伪称自动，给出可验证替代或阶段性手动选择。
- 交付可维护配置、单一规则列表、必要生成/导入步骤、备份与回退；优先用 GUI，无需用户另维护两份规则或服务器名单。模板脱敏；真实凭证由用户私下/本地填入。测试不同中立域名应分别走 LC/HOME、两组协议健康/失败/恢复、同时访问、客户端重载/退出瞬间 IP 和 DNS 防漏，旧固定节点可一键切回。用户的 Personal Network Guard（安全监测）与 NetLab（质量监测）可能用于 P4 验收，独立项目不混入本仓库。
- P3B 先交付离线模板/说明和可复现测试脚本、用户本地填写/复用现有节点（不得要求将原始 config.json 或完整 URI 发到公开仓库）。不要让 Codex Cloud 假称已操作用户 Windows。先用独立测试规则，例如两个中立域名分别走 HOME/LC（用户可选择后替换），确认当前客户端规则、目标 DNS 同组策略和各出口 IP；必要时先手工双出口，之后增加自动主备。若当前 GUI 不支持，评估自定义完整配置或可回退便携副本。尽量避免额外常驻进程。
- P3 首次提交 reports/P3.md 与所需脱敏模板；分列 P3A 实测与待用户验证、P3B 离线可行性、用户本地操作、测试矩阵、回退、未验证项。用户实机结果回来后再审核是否切换日常默认配置，不能把云端测试等同 Windows。

## P4｜后续验收与寿命维护

真实动态 IP 变化后解析/恢复、冷启动自启（单独安排维护窗口）、长期轻载性能与防泄漏、各出口故障演练。新 HY2 自签叶证书固定 SHA256，2028-01-15 UTC 到期，2027-12-15 UTC 前安排轮换；更换证书需同步更新固定节点及自动组合的 pin（不得跳过认证）。HOME 续费状态/到期风险在用户控制台确认。P4 完成前不承诺全面稳定性。
