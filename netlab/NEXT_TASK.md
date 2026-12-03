# VPS NetLab V0.1 — 快速诊断与本地历史基础（2026-12-02）
状态：待开发。独立于 network-tuning/NEXT_TASK.md 的实机调优；先交付小型可运行版本，不等待完整工具，不在本任务修改 VPS。Work 设计与验收，Codex 实现，用户 Windows 实测。后续 V0.2 后台与故障捕获、V0.3 VPS 采集器与迁移、V0.4 双向/混合负载、V0.5 独立多协议测试入口、V0.6 参数对照、V1.0 综合验收；不提前实现全部。
## 功能与结构
Python + Rich（可降级纯文本）+ SQLite 标准库；复用现有 curl、PowerShell、R07B Quick 测量代码，先检查其实际行为和测试证据。参考 YABS 模块/JSON、iperf3 结构化双向测试、Flent 混合负载、SmokePing 延迟分布、Uptime Kuma 多目标事件、Beszel agent 部署、NetWatch 实时终端。查许可证与依赖，记录借鉴/复用/拒绝理由，不整套搬运或引入不必要组件。首版只实现 Windows 本地，不要求管理员、不依赖 AI、SSH、在线 CDN；离线报告可查看。提供明确的首次安装、依赖锁定/校验、Start.cmd、Quick.cmd、打开最新报告和目录、备份；已有 Python venv 可用，不强制安装桌面程序。网络断开后已安装工具仍能运行。
- 数据模型从第一版支持设备、接入网络、线路（有序多跳）、节点、配置版本、目标、运行、逐请求样本、基线、事件；稳定ID，机器替换不覆盖旧记录；设备标称上下行、共享容量/配额可未知；保存输入并支持修改、停用、选择多条线路。配置与历史分离，SQLite schema version/migration、事务/备份；本地地址与敏感参数不进入公开库。未来适配器按能力注册，不硬编码 CS、YT、HY2/VLESS，不认识的协议仍可做通用探针。V0.1 单活动 SOCKS 路径逐个测试，多选时明确要求切换/验证或已有独立端口，不能声称同时测试未配置的节点。
- 快速模式：立即显示本地网卡/网关、网络/代理/TUN 状态，少量网关和入口 ICMP/TCP 建连（不应答单列）、多个固定 HTTPS 小对象及限量下载（继承 R07B 4MB/12s 或可配置），出口与目标边缘/地址族、实际字节/预期字节/耗时/失败、采样窗口真实网卡流量。直连参考在 TUN Off 或有经验证的直连路由时才标为直连；--noproxy 不等于绕过 TUN。显式 SOCKS 的实际节点通过端口/入口证据核验，不能验证时标记用户声明；禁止为测试自动切换生产节点或 TUN。并行轻探针、重负载串行，整体超时、取消/失败保留部分数据；默认主动载荷≤10MB/线路/次（含小对象与失败；额外封装另计），多线路显示预算。测试目标不可用不阻塞其他项；不得绕过证书检查。
- 实时中文终端：固定摘要区域、进度、当前线路/协议/模式/实际或未知入口、每项状态与时间、最近测得容量、实际使用量（分别收发且注明网卡范围）、应用有效吞吐、TTFB、完整耗时、成功/部分/超时、异常及下一步。不要把低使用量判成容量不足；没有服务器数据不能断言香港网卡满载或具体公网故障。区分未测、不适用、失败和未知，支持纯文本无颜色；不会刷掉最终总结。HTML 离线报告含结论、证据、测试条件、历史比较、明细/图表，数据资产内嵌或本地，不依赖外网；CSV/JSON/脱敏 ZIP 可选导出。报告按模式/日期/运行ID，提供历史查询和一键打开；记录实际工具版本、UTC/本地时区、测量口径。
- 诊断基线：套餐利用率与历史保持率分开，另有应用体验指标；缺标称值仅跳过套餐比较，缺历史显示建立中。历史按设备/线路/节点配置版本/方向/目标/地址族/接入网络/TUN/测试方法分组，记录样本量、近期中位/范围、初次验收与可重复高性能锚点；少样本不强判；异常不自动污染正常基线，基线纳入规则可审阅/重建。初始可配置阈值如历史保持率<50%严重、<80%退化，只作参考且结合失败/TTFB，不把历史低速当套餐达标。诊断输出观测事实、可能范围、依据、置信等级、下一步；ICMP未回复不等同传输丢包，接口流量差不等同重传；没有分段证据则显示未定位。使用 R01–R07-B 脱敏样本和合成异常测试规则，不把过去未经核验 HY2 算法标签当事实。
## 验收与交付
先实现最小闭环，Windows 一次启动→首次档案输入→快测→实时摘要→HTML→SQLite 历史→再次运行复用。至少测试：10/100Mbps 同样8Mbps不同套餐判断；无带宽/无历史；TUN on/off；SOCKS 不可用/错误节点；目标超时/部分收包；两条线路档案与停用/替换；断网仍看报告；重复运行/中断/数据库备份恢复；脱敏 ZIP 无真实地址、密钥、节点配置、用户名路径。模拟和自动测试与真实 Windows 验收分开，不声称云端 Linux 代替 Windows 实测。记录测试命令、结果、失败、未实现边界、运行开销和依赖；提供小型交付包/清晰安装说明、版本与校验值，用户只需一次操作反馈。提交源码、测试、README、设计说明及 results/V0.1.md；保留原 network-tuning 证据与脚本，不覆盖。公开仓库仅通用代码、模板、脱敏数据；不上传用户实际档案/凭据/数据库。不得安装 VPS agent、改生产配置或自动进入 V0.2。后续 agent 设计预留 SSH 别名/只读能力探测、无公网监听、独立滚动日志、按需限量测速、安装/升级/卸载与离线补取。
参考 https://github.com/masonr/yet-another-bench-script 、https://software.es.net/iperf/ 、https://flent.org/ 、https://oss.oetiker.ch/smokeping/ 、https://github.com/louislam/uptime-kuma 、https://github.com/henrygd/beszel 、https://github.com/nks-hub/netwatch 、https://rich.readthedocs.io/ 、https://www.sqlite.org/ 。以实际可用性与许可证核对为准。

## Work 接手审核与实施补充（2026-12-02）
状态：设计审核通过，待 Codex 启动。原任务范围全部保留，以下仅细化 V0.1 实施与验收。
- 快速启动：允许最小档案（未知协议/带宽），Quick.cmd 复用最近档案；立即显示进度，目标正常环境启动后 3 秒内显示、单线路 45 秒内完成（不计安装与用户输入，超限报告原因）。错误输入可重试，取消和超时保存已取得的部分数据并清理子进程。
- 路径与隐私：声明、观测、核验状态分开。SOCKS 归属或相同台湾出口不能独立证明节点/协议；IPv4/IPv6 差异不单独判错。TUN 开启或未知时不称 --noproxy 为真实直连；外部直连探针默认关闭，明确启用时提示真实出口可能暴露。显式代理失败绝不自动改直连。独立安全探针继续，不修改系统代理、节点、路由或 TUN。未知/变更路径保留测量但默认不进入正常基线。
- 指标：实际应用字节×8/墙钟秒/1e6 为十进制 Mbps；用单调时钟计间隔，UTC 计事件。记录预期/实际字节、HTTP/curl 状态、TTFB、总耗时、目标、地址族、方法；长度及已知哈希（如适用）符合才算完整成功。部分速率单列，未知/缺测不填零。4 MB HTTPS 快测不叫最大容量；8 Mbps 对 10/100 Mbps 分别为 80%/8% 标称参考比，不等于真实端口利用率或健康等级。网卡按稳定接口标识分别计算 RX/TX，识别计数重置与物理/虚拟重叠，不盲目相加。配置变更产生新快照；历史按可比条件隔离，少样本列原值。
- 流量：默认每线路主动应用载荷≤10 MB，统一预算，失败/重试/重定向均占用，默认无隐式重试，重负载串行。探测 curl.exe 版本；不能只依赖 Content-Length 或旧版本 --max-filesize 限制未知长度响应，须验证有界读取/终止方案，否则跳过无法安全限制的下载。报告额外封装、后台流量不在应用预算内；不把错误页当测速成功。
- 数据：运行目录与源码隔离，忽略私有数据。脱敏 ZIP 从允许字段生成，测试真实形态的合成 IPv4/IPv6、URL query、路径、用户名、密钥哨兵（含文件名、日志、HTML/CSV/JSON）；HTML 转义，资源全部本地。SQLite 一致性备份（backup API 或等效），恢复到独立目录验证，不覆盖运行中库。
- 开发：内部两检查点，先最小闭环（档案→探针→SQLite→终端/HTML），再补诊断、失败处理、历史、备份与交付。只修改 netlab/；仓库级 CI/ignore 若必要说明最小改动。先查 R07B Quick ZIP 源码与实际行为；原任务开源参考做简短许可证/用途表，不要求全部安装。使用 localhost HTTP/SOCKS、合成异常和历史脱敏样本；Linux 模拟、Windows CI、用户实际 Windows 分开报告。
- 验收门槛：A 快速启动/档案复用/不改系统；B 路径未知与代理失败不直连；C 完整/部分/超时/取消与预算；D 套餐/历史/应用指标区分；E 历史隔离/配置替换/备份恢复；F 网卡重置/不重复计数；G 离线报告与样本一致/脱敏哨兵；H Windows 非管理员双击、中文含空格路径、纯文本降级。每项给命令、预期、实际、证据及通过/失败/未测。results/V0.1.md 提供 commit/PR、版本、交付包 SHA-256、安装说明、限制；建议独立分支/PR，由 Work 审核后合并，不进入 V0.2。
依据：R07-B/R07-C 报告、证据索引及 r07b/screen/requests.csv、r06/routes.csv、r07c/candidate.csv 字段样例。部分收包与成功重测分别保留，声明配置不等于实际算法；20 MB、自有目标混合负载与 4 MB 外部快测不可混合基线。技术参考：https://curl.se/docs/manpage.html 、https://sqlite.org/backup.html 、https://learn.microsoft.com/en-us/powershell/module/netadapter/get-netadapterstatistics 。

## Work 首次 Windows 试用验收与优先修订任务（2026-12-03）
**状态：alpha.1 已实际启动，核心快测未通过；不合并、不进入 V0.2。** 下一轮先做 alpha.2 可用性修订并交付独立 Windows 试用包；原阶段二其余功能保留待办，不把全部功能塞进本轮。Codex 在 netlab/v0.1 既有实现上继续，先读取 main 此最新版。只改 netlab/，不改真实 VPS、代理配置或 network-tuning/。

### 试用证据与判断
用户 Windows 非管理员权限状态未核实，双击/菜单启动成功，首次档案保存成功；线路声明 CS、Hysteria2、TUN off、SOCKS 10808、入口留空。网卡数据超时；本地 SOCKS TCP 建连成功 0.14 秒；出口观察、16/32 KiB HTTPS、4 MB 下载全部显示 curl 版本不足；应用载荷 0/10,000,000 B、总耗时 12.3 秒、部分完成，报告路径落在 LOCALAPPDATA。未验证实际节点、协议、业务吞吐或报告内容。不能据此判断 CS 网络故障。源码已确认协议字段为自由文本、探针不按协议分派、Windows 快照一个 PowerShell 子进程限时 5 秒、curl 版本检测失败也会归类为不支持；具体 curl 版本/路径和 PowerShell 超时子项仍未知。用户反馈：交付 ZIP 杂乱、协议输入无实际意义、报告难找。

### P0：先解决实际运行阻断
1. 发布包自带经过验证的 Windows curl（受维护的兼容版本，至少 8.4.0 且通过真实字节上限回归），或有同等可靠的离线有界实现；不要求用户手工升级系统 curl、修改 PATH、安装管理员软件。优先选包内可信工具，明确记录实际路径、版本、架构、能力检测和失败原因（缺失/版本过低/启动超时/版本解析失败分别展示），适配支持的 Windows 架构；如分发第三方二进制，核实官方来源、固定版本、完整性校验、许可证及依赖，记录在 docs/，交付包含所需许可证；使用可重复构建/打包，不把无关二进制塞进仓库。即使依赖异常，保留其他安全可行探针及证据，禁止静默直连、禁用 TLS 校验或放松既定 10 MB 预算；旧 curl 的未知 Content-Length 响应不能仅靠 --max-filesize。验证超长分块、部分下载、超时、预算耗尽；任何不可安全执行的项目明确跳过。官方依据：https://curl.se/docs/manpage.html 与 https://curl.se/windows/ 。
2. 网卡快照拆分/独立限时，避免单个 Get-NetIPConfiguration / Get-NetAdapterStatistics / TCP 监听归属查询失败丢掉所有证据；优先快速取得网卡计数，合理回退；记录具体子项、耗时、退出码、脱敏错误原因，保持整体限时（正常环境 45 秒），不需要管理员。用真实 Windows 或 Windows CI 验证冷启动、中文含空格路径及慢/失败子项不影响 SOCKS/HTTPS，缺失值不得填零。区分本机接口状态、实际流量和代理应用指标。

### P0：用户交付包与便携数据
3. 独立、版本化 Windows ZIP（例如 VPS-NetLab-0.1.0-alpha.2-windows-x64.zip），解压即看到 Start.cmd、Quick.cmd 和简明使用说明；主菜单支持一键打开最新报告及数据目录。程序依赖、内部启动脚本放 app/ 或 tools/，许可证等放 docs/；禁止交付仓库全量 ZIP、network-tuning、开发任务、测试夹具、缓存、真实配置及日志。必要 Python 运行时/依赖需说明，优先简化一次性准备，已有兼容 Python 可复用，不依赖联网完成每次启动。提供实际可下载的独立包链接（可用 GitHub release/预发布资产或可下载构建产物）、SHA-256、架构及最短使用说明；若环境无法上传资产如实说明，不得以仓库源码 ZIP 冒充交付包。
4. 默认便携模式：以 Start/Quick 所在 NetLab 根目录（非调用时 CWD）为基准，reports/（历史 HTML，并提供一键最新报告）、data/（SQLite）、config/（私有档案，如实际存于 SQLite 说明）、logs/、exports/、backups/ 按需创建；app/、tools/ 只放程序及必要工具。保留 --data-dir 等明确覆盖方式，不静默回退至 C 盘或写入系统目录；只读目录显示清楚原因与解决方式。报告可离线浏览，文件名/目录可辨认时间和线路但不带敏感信息，移动整个目录仍可用（相对引用）。对 alpha.1 LOCALAPPDATA/VPS-NetLab 数据提供一次性可选迁移/导入，先复制一致性数据库和报告并验证，保留旧文件，不覆盖已有新数据；说明版本升级仅更新程序而不清空私有数据，测试重复升级/迁移。公开仓库仅通用模板与合成证据；私有目录 gitignore。

### P0：档案与协议有实际意义
5. 首次建档使用标准选项：VLESS、Hysteria 2（HY2）、AnyTLS、其他/未知；旧档案/导入的 hy2/HY2/Hysteria2/Hysteria 2 大小写及空白归一到 hysteria2，保持原输入可追溯；不能把 Hysteria 1 自动当成 2。未知协议仍支持通用检测。区分设备、线路、节点、代理协议、底层传输、入口地址/端口、本地 SOCKS 端口、TUN、配置版本、路径声明与核验状态；同设备不同协议节点/配置历史不得混淆，修改既有档案保留旧快照。正常快测选已保存档案或复用最近档案，不重复填写；显示本次声明路径与实际证据，切换节点/协议由用户操作，未核验不可冒充实测协议。
6. 定义统一能力注册及探针选择：本地网卡、SOCKS、相同目标/载荷 HTTPS、出口等为跨协议可比公共层；入口探针按实际传输能力分派，HY2 QUIC/UDP 不以入口 TCP 建连失败判断 HY2 故障；没有可靠的 UDP/QUIC 应答或核心统计能力则明确未测/不适用，不把 UDP socket send/connect 成功、ICMP、SOCKS TCP 开放等伪装成 QUIC 通信或业务丢包；VLESS 不能仅凭协议名推断传输（支持实际 RAW/TCP、WS、XHTTP 等配置）；AnyTLS 按实际传输/安全配置，TCP/TLS 可观测指标与真实 AnyTLS 会话验证分开；不自动探测私有入口，需用户明确允许。只实现 V0.1 安全可测的分派、通用测试与状态，不要求本轮搭建完整协议客户端、主动认证探针、服务器采集器或直接读取含凭据配置；专属握手/QUIC RTT、loss、连接复用等有可观测证据再扩展到后续阶段。参考：https://v2.hysteria.network/docs/developers/Protocol/ 、https://xtls.github.io/en/config/transports/ 、https://sing-box.sagernet.org/configuration/outbound/anytls/ 。

### alpha.2 验收（先于原阶段二其余项）
- 交付实物 ZIP 清单与校验值；根目录简洁，双击两个入口，无需手工换 curl，正常情况下不重复填资料；解压在非 C 盘且路径含中文和空格，报告/DB/日志全部在包目录，移动后可读，升级/迁移数据保留。用合成旧档案验证归一及无损迁移。
- Linux 模拟/自动测试、真实 Windows 或 Windows CI、用户 Windows 实测分开；验证无/旧/无法解析 curl、成功 HTTPS、小对象/限量下载、部分/超时/超预算、禁止直连；网络可用且正常时至少一个 HTTPS 小对象和限量下载真实完成并有非零有效字节，报告与 SQLite 一致；慢网卡子项不阻断其他项目、状态与错误证据清晰。
- 协议别名表与选择器测试，HY2 与 TCP 型传输选不同入口探针，未知不假装协议已核验；同类公共指标保持相同口径，不能把未实现协议特定能力写成已测。保存档案重复运行并确认路径/配置版本。
- 更新 netlab/results/V0.1.md：用户 alpha.1 反馈摘要（去用户名/实际文件路径等私有信息）、修复、实际测试命令及证据、未测项、交付链接及 SHA-256；记录 commit 和版本，提交分支后通知 Work。Work 代码/证据审核及用户 Windows 试用通过后，再安排原阶段二剩余项。当前不要合并 main，不直接进入 V0.2。



## Work alpha.2 Windows 复测与 alpha.3 局部修订（2026-12-03）
状态：alpha.2 HTTPS 实测通过，Windows 网卡采集未通过；V0.1 不合并。仅处理 Windows 本地采集、采样时序与报告状态，不新增后续阶段功能。证据为用户 12:30:31 (UTC+8) 的 alpha.2 HTML（原件私有，禁止将完整报告、路径及设备档案上传公开仓库）：Python 3.13.11 x64，HTTPS 四项 HTTP 200，出口观察 212 B、16 KiB 和 32 KiB 全量，4,000,000 B/4.971 s=6.44 Mbps，TTFB 0.357 s；总应用载荷 4,049,364 B；SOCKS 本地 TCP 成功。counters/start 5.009s、gateways/start 6.009s、owners/start 7.370s、counters/end 5.685s 均 timeout，无任何网卡行或网关/监听进程证据。协议声明 HY2，但节点未核验。不是网络故障证据。
源码审核：alpha.2 虽拆分查询，但每项仍新启动 powershell.exe，start 三个并行，end 又启动；stderr 被丢弃，尚不能断言究竟是启动、系统 API、命令执行、并发还是其他环境原因。另 run_quick 先异步提交 windows_snapshot 而不等待有效起始计数即可开始 HTTPS，慢采集时首批乃至下载已开始，不能保证网卡窗口覆盖该流量；interface_usage 以查询返回时刻近似采样时刻，缺少覆盖检查，报告“完成”仅指 HTTPS，容易误读为全局通过。
- P0 调查：在 Windows CI/真实 Windows 上逐层定位 powershell.exe 启动（空命令）、单独枚举/计数/网关/进程每个调用与并行对比；记录耗时、退出码、具体脱敏错误。Linux mock 不能作为 Windows 验收。查看既有 R07 系列实际 Windows 采集实现。若无法复现用户环境，提供一次性只读 self-check（无管理员、不会外发/改系统，自动记录结果）供用户按需运行，不反复让用户手工排障。
- P0 改法：优先评估 Windows 原生 IP Helper API GetIfTable2 / MIB_IF_ROW2（64 位 InOctets/OutOctets、GUID/LUID、接口类型/状态等，正确 ABI 与 FreeMibTable）或成熟 psutil pernic（核查 Windows x64/ARM64、Python 3.10+含3.13、许可证、固定依赖、离线交付；nowrap=False/明确处理计数重置）。基于 Windows 实测选择最小可靠实现，而不是仅把 PowerShell 延时拉大；Windows 原生 API 查询失败仍有受控超时/替代方法，避免阻塞核心 HTTPS。网关与 SOCKS PID 归属单独考虑 GetAdaptersAddresses / GetExtendedTcpTable 等原生 API 或经验证方式，互不阻断。只读，不提权、不改变系统。
- P0 采样：起始计数成功后开始负载；若起始计数在短截止内未取得，立即继续 HTTPS 并标记网卡未测/窗口不覆盖，而不是事后补一个伪起始计数。结束计数对应负载结束，记录单调时钟采样时间与负载起止，按接口稳定 ID、同一统计口径计算 RX/TX 字节和平均 Mbps；计数重置、接口消失、非正窗口/不覆盖标为不可比较。物理/虚拟/回环分列，禁止盲目相加。网卡流量含后台和封装，不是重传或独立线路容量。
- P0 用户报告：总运行状态区分 HTTPS 成功与本地采集部分完成，突出失败项和下一步；空表显示原因/未测，不填零。保留 alpha.2 已通过 HTTPS、预算/证书/SOCKS 路径、协议别名、便携数据及独立包等回归；不回退原有体验。
- 验收：Windows CI 或真实 Windows 非管理员采到至少一张活动网卡两次有效字节计数与采样时间，测得有流量时合理变化、可与 Get-NetAdapterStatistics 或系统工具同窗口对照，独立网关/PID 查询失败不拖累计数；自动数据测试覆盖慢起始、计数重置、接口变化、部分失败和报告一致性。Windows 用户最终复测仍必要，若 CI 不可用明确报告，不能只靠 mock 交付宣称已修复。结果追加 netlab/results/V0.1.md，交付 alpha.3 小型独立 ZIP 与 SHA-256，原分支继续，不合并、不改 network-tuning/ 或 VPS。
官方参考：https://learn.microsoft.com/en-us/windows-hardware/drivers/network/getiftable2 、https://learn.microsoft.com/en-us/windows-hardware/drivers/network/mib-if-row2 、https://learn.microsoft.com/en-us/windows/win32/api/iphlpapi/nf-iphlpapi-getextendedtcptable 、https://psutil.readthedocs.io/stable/#psutil.net_io_counters 。

### 用户追加对照实测（2026-12-03）
用户在同一台 Windows PC 的已打开 PowerShell 中分别运行（单次测量）：
- `Measure-Command { powershell.exe -NoProfile -NonInteractive -Command "Write-Output OK" }`：6.7106304 s，包含新 PowerShell 启动、简单命令和退出，已经超过 alpha.2 counters 5s / 其他查询 6s 的期限。
- `Measure-Command { Get-NetAdapterStatistics }`：6.6955053 s。
- `Measure-Command { [Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() | ForEach-Object { $_.GetIPStatistics() } }`：0.2387663 s。
结论：新 PowerShell 进程生命周期开销足以解释 alpha.2 超时，已运行 PowerShell 内的 .NET 网卡计数查询很快；Get-NetAdapterStatistics 本身也慢（其模块加载与实际查询未分别计时）。不再将网卡自身或 Python subprocess 错误当已证实根因；确切启动慢原因尚未定位，不需要为 NetLab 修改用户系统。优先实现不依赖每次新建 PowerShell 的本地计数方案（原生 API/psutil）；如果需要 PowerShell 回退，评估一次启动持续复用，首次启动开销单列，不拖累快速测试。把 6.71 s 子进程慢启动作为回归夹具，确认计数与 HTTPS 互不拖累且采样窗口有效；不要再次要求用户重复这三项检查。保留上文其他验收门槛。

### alpha.3 日常快测可靠性设计与验收细化（2026-12-03）
用户明确要求适合日常使用、减少工具自身故障。此次只加固现有快测，不提前实现长期后台监控、协议完整客户端或新增重负载。以下为 Work 推荐设计，具体原生实现以 Windows 验证决定。
1. 架构：统一探针接口（输入、能力、截止时间、预算、结果、错误类别、采样时间、方法/版本），将网卡计数、网关、SOCKS、HTTPS、入口/协议、存储/报告独立；优先直接 Windows IP Helper API 获取网卡/网关/PID（GetIfTable2/GetAdaptersAddresses/GetExtendedTcpTable），若 psutil 的实包兼容性/测试更好可选择，记录依赖/许可/安装和取舍；PowerShell 仅可选回退且默认不重复启动，不让其卡住关键路径。保留当前已实测成功的 Python HTTPS / SOCKS5h。不要为“零依赖”自行编造不可靠 ABI；Windows x64/ARM64分别测试或明确未经验证。
2. 运行：Quick 双击复用最近明确档案，3 秒内显示进度（不计首次建档），本地起始计数使用短截止（建议 1–2s，实测调整），正常先完成计数再启动负载；失败即继续其他独立项目并标记网卡未测，不能延迟捕获短暂异常；结束计数独立，窗口有效且计数同口径才计算，单调时钟记录。元数据/网关/PID等并行但不拖累负载。默认总时限45s（包括清理/报告，超限需说明），每探针独立截止，不允许 ThreadPoolExecutor.shutdown(wait=True) 或不可中断 API 无限阻塞；必要时用可取消隔离执行单元，避免僵尸任务/进程；用户取消仍保存已完成结果。不得重复自动探测未知/未授权入口、自动调整节点/TUN或回落真实直连。
3. 失败降级：检测工具不可用、测量目标不可用、实际网络失败、未测/不适用、超时/部分完成以及用户取消分别分类。对本地采集如主方法即刻失败且短预算允许，可用经验证的备用方法；两个采样必须同一计数口径，不能把混用来源结果拼成速率。慢 PowerShell 仅按需诊断，不因失败自动反复重启；失败原因记录一次，本次后续该方法停止重复尝试（下次运行重新判断）。对网络探针默认不盲重试，轻量替代目标若确有意义必须明确目标/方法变化、严格计入既定10MB总预算，另列原失败，不掩盖真实网络抖动或混入原目标历史；断网/代理不可用时本地检查、存储和离线报告仍有效。保留 TLS 校验。
4. 用户体验：主菜单/Quick 两入口与便携目录保持不变；无需手工安装 curl、临时联网安装依赖或提权。启动即显示时间、档案/路径声明、简洁进度；结束列各关键模块成功/失败/未测、有效应用 Mbps/TTFB、各接口 RX/TX 平均 Mbps及窗口（若可测）、可理解原因、下一步、一键报告。整体状态成功/部分完成/取消/无法运行与各模块独立状态分开；“线路未测”不写“线路故障”；错误日志保留具体异常类别/系统错误码、采集源、耗时、尝试次数，脱敏后才共享。日志/SQLite/报告写入失败亦明确说明，尽量保留可读取的部分结果。
5. 验收重点：Windows 非管理员、真实解压包、普通及中文含空格路径、冷/热启动、连续10次本地网卡采样（非外网测速，记录每次耗时/计数变化/失败数）、至少两次完整快测（实际网络测试按环境与预算）、模拟 PowerShell 启动6.71s和不可用/网卡查询失败/网卡计数重置/网络断开/代理拒绝/HTTPS目标失败/取消、报告路径与历史复用；检查时间上限、首屏、子进程清理、证据保留和原有 alpha.2 至少两项小对象/下载回归。验收目标是在正常环境不因外部 shell 启动而使网卡检测失败；网络异常本身不要求强行成功，必须准确分类。分别报告 Windows CI、用户实测及 Linux 模拟，不虚报成功率。交付仍 alpha.3，测试与打包可重复；结果报告列出保留、修复与未测边界，用户只需正常双击复测一次。

### Work alpha.3 实际 Windows 验收：未通过（2026-12-03）
用户 13:31:36 (UTC+8) 的 alpha.3 HTML：HTTPS 4/4 HTTP 200，4 MB 完整接收 / 4.838s = 6.614 Mbps，TTFB 0.352s，SOCKS TCP 0.087s，总应用载荷4,049,368 B，总耗时8.12s；报告正确显示部分完成。counters/start GetIfTable2 timeout(parent_deadline)，end 未测；gateways GetAdaptersAddresses timeout 4.271s；owners GetExtendedTcpTable timeout 2.485s。网卡表为空。节点仍未核验。用户实际环境未通过，不合并、不进入 V0.1 剩余功能或 V0.2。原报告私有，不上传完整 HTML。
独立核查 GitHub Actions 47040921758 windows-x64 job success（包括测试、计时、受限令牌），说明 CI 可用但不代表用户环境通过。源码 windows_metrics.py: query_windows 每次执行 [sys.executable, "-B", windows_native.py, kind, port]；netlab.py 同时启动三个子进程，START_SECONDS=1.75、METADATA_SECONDS=2.5。虽已不调用 PowerShell，但仍依赖反复启动外部 Python、加载模块与等待 IPC；实际报告未记录进入子程序/调用 API 的时间，所以不能断言原生 API 自身慢。与 alpha.1 curl 和 alpha.2 PowerShell 子进程超时一致，子进程开销是首要假设。不要仅扩大超时或再次换 shell。
alpha.4 限定为实际 Windows 采集修复：先在已有 self-check 增加独立计时：同一主 Python 进程直接调用已核查 API（加载 DLL、调用、解析分别计时）、空 Python 子进程/单个 helper 串行与并行（父方创建、子方入口/调用/返回），区分启动/IPC、API、解析、截止；不要求用户重复此前 PowerShell 测试。优先以常驻主 Python 进程的受控本地采集实现取代每次 spawn，评估已验证 ctypes ABI 或成熟 psutil；采集在有短截止的有限后台调用执行，API 若挂起不得在本次无限建线程、阻塞 Python 退出或污染负载窗口；隔离/持续复用的 worker 只有在必要且经实测能快速就绪时用，不能以每次冷启动作为关键路径。保留所有 alpha.3 有效时序、预算、TLS、报告、存储、错误分类及 Windows CI 测试。CI 新增慢/失败的子进程环境回归，证明正常采集不依赖 subprocess.Popen；对直接查询进行至少10次实际采样并对照接口统计。提供一个便携包内一键 self-check（一次操作、仅本地、无网络、自动生成可脱敏报告，含直接和子进程对照；不要为诊断添加大量无关脚本），若实际用户机仍失败则先使用该证据定位后再改，不再靠猜测重复发布。用户实际复测必须至少有一张活动网卡起止有效且有合理流量变化，网关/PID 独立；如不通过继续针对性排查。仅修复现有回归，勿扩展开发规模，提交 results/V0.1.md、独立 ZIP 和 SHA-256，不改真实 VPS 与 network-tuning。

### Work alpha.4 用户 Windows 实测验收（2026-12-03）
**alpha.4 核心快测修订通过，结束网卡采集专项修复。V0.1 完整功能尚未验收。** 用户 14:17:28 (UTC+8) 的 alpha.4 HTML：HTTPS 4/4 HTTP 200，4,000,000 B / 5.218s = 6.133 Mbps，TTFB 0.769s，总应用载荷 4,049,368 B，运行10.19s。网卡 GetIfTable2 起始0.415s、结束0.002s、GetAdaptersAddresses 网关0.395s、GetExtendedTcpTable 监听PID0.388s，均成功；原生起始计数先于HTTPS全段、结束计数晚于HTTPS，窗口6.455s，物理 WLAN RX 4,317,491 B/TX 181,274 B，对应5.351/0.225 Mbps，实际非零流量，满足用户采样验收。物理与多个过滤接口计数相同，不能叠加；应用下载5.218s与网卡6.455s窗口不同，速率不直接作差。节点未核验，协议专属/入口未测是权限与档案边界。网关 ICMP 超时3.265s，源码仍调用 ping.exe 子进程、2s期限，不能认定真实网关故障；列为已知非阻断项，在下一批改进中评估原生 ICMP 或可靠低开销实现，并改善报告默认突出物理/有效接口、折叠重复虚拟接口（原始证据仍保留）。Windows CI 47048138317 的 job/各验证 step 已独立查到 success；ARM64 仍未实测。原 HTML 仅私有归档，不上传真实地址、PID、路径。
结论：保留已验收进程内采集与 HTTPS 核心作为稳定基线，不针对次要 UI/ICMP 单独反复发包；后续可按原 V0.1 阶段二剩余功能分批开发、集中验收。下一批任务由 Work 单独安排，暂不合并 main、不进入 V0.2、不修改 VPS/network-tuning；无需用户重复网卡自检，除非有新复现。Codex 下次更新 results/V0.1.md 记录此脱敏用户实测和未测边界。

