# 智能节点工作台 · 第二阶段本机接口

Python 3.10+ 标准库。调用者在本机持有私有对象。没有 HTTP 服务、遥测、密钥上传或后台切换。默认存储根目录由 `common.DEFAULT` 指定。只向错误提示或日志传递 `common.reason(exc)` 和 `verify_windows.diagnose` 的结果，不记录异常原文、路径、子进程输出、项目对象或网络响应。本机界面可显示当前安装位置和用户选中的节点别名。

| 模块 | 输入、输出与边界 |
| --- | --- |
| sources | `discover(running_only=True)` 枚举运行位置，空结果再检查常见目录，`location(folder,data,core)` 返回绝对位置字典。用 `check_version(loc)` 限定 v2rayN 7.25.6 与 Xray 26.10.10（701af60）。`profiles(data,ids)`、`routes(data,id)` 按源 ID 读 SQLite，省略 ID 仅列目录。后者指定 ID 时返回原规则与有效域名策略。data 是 Path。 |
| matcher | `analyze(p, target, port=443, net="tcp")` 读取单套 schema 3 视图。复用 `policy.indexed_rules` 的实际分支顺序。返回首个可能或确定的行号、稳定编号及条件路径。tag 为空表示尚不能确定。无行号且有 tag 表示使用默认出口。 |
| comparison | `difference(a,b)` 对照两份规则集，`Side` 引用草稿和内存中的上次副本状态。只说明配置差异，不证明实际加载。 |
| policy | `project()` 提供兼容的 schema 3 单套起点，调用者传入 location。规则导出含 schema、default、domainStrategy、rules 和可选 exits。见 [最小示例](example-rules.json)，不要用示例替换原白名单。导入先 `import_plan(data,legacy_names)` 预览保留行及旧辅助项，再 `import_rules(rows,mapping,logical)` 明确映射。logical 仅用于本工具导出。单独的协议锁定规则不支持。 |
| nodes | `from_profile(row,app)` 或 `from_text(text,app,data_path,location=loc)` 生成单个出站。用 `candidate(outbound,group,alias,source)` 构造候选，`changes(old,new)` 返回脱敏类别，获得本地确认后 `put(project,entry,nid,confirmed)` 返回节点 ID。刷新用原 IndexId，替换保留本地 ID，别名不参与路由。 |
| books | `upgrade(source,folder)` 投影旧项目。`check(project)` 核实引用和稳定标识。`for_mode(project,mid)` 按组合选择规则、策略、默认出口和来源。`refs(project,sid)` 返回引用它的组合 ID。 |
| editor | `Draft(folder)` 持有完整工作副本、上次发布版、当前规则集和草稿校验标记。选择规则集只在内存中进行。详见下方更新顺序。 |
| compose | `generate(project)` 返回组合 ID 到完整私有配置的映射。一次读取节点及全局基线，按组合引用的规则集分别编译路由、DNS、保护项和未命中时的首个出站。只生成明确建立的组合。 |
| publish | `save(project,folder,preview=True)` 只做准备与语法检查。工作台编辑请走下述草稿事务。底层整版写入返回 changed、removed、rules、published。`current(folder)` 返回版本目录、项目和清单。清单摘要仅用于本地完整性和变化检查。`rollback(folder)` 检查后切回上版。 |
| publish | `copies(folder,mid)` 查找完全匹配的自定义文件。`enroll(folder,mid,index_id,confirm=True)` 登记单个副本。`apply(folder,mid,confirm=True,restore=False)` 仅替换已确认且未漂移的 GUID 副本，返回是否实际替换。restore 使用该副本前一备份。不能直接写运行文件或 GUI 数据库。 |
| verify_windows | `diagnose(folder,loc)` 返回 schema、steps、modes、generatedUTC、network，部分项目在未生成时省略。modes 逐项包含序号、匹配副本数、绑定状态、加载证据和出口状态。`inspect_mode(folder,mid)` 在本机核对活动类型、绑定 ID、文件、运行记录和规则，含本地别名，不能直接导出。`establish(folder,mid,progress=None)` 只返回内存中的 Baseline，含时间、两个出口、组合 ID、版本 ID、项目摘要和配置摘要。`compare(folder,mid,baseline,progress=None,*,on_ip=None)` 返回按出口分类的结果。 |
| history | `summary(folder)` 只读统计。`preview(folder,keep=None)` 在锁内生成含核对标记的预览。`cleanup(folder,plan,confirm=True)` 只处理这次确认的范围，返回 versions、backups、freed 实际移除数和字节数。`configure(folder,plan,enabled,confirm=True)` 仅保存确认的保留设置。`disable(folder)` 关闭自动清理。 |

## 修订 7 的多出口兼容

- 项目继续用 schema 4，单套编辑视图用 schema 3。可选 `exits` 为出口 ID 到显示名的覆盖表。LC、HOME 在旧项目中隐式存在。新增出口 ID 由 `x_` 加 32 位十六进制字符组成。direct、block 永远是独立动作。删除前检查规则、默认、节点和组合引用，名称不参与推断。
- 规则导出仍不含节点或凭据。只有引用自建出口时才附其编号和名称。导入保留旧 proxy 映射，外部原始列表及陌生 ID 必须显式映射。导入含保留标签冲突的元数据会拒绝。
- `egress.required(view)` 统计有效业务和默认代理，`egress.missing(view,mode)` 返回缺失 ID。允许缺项留草稿。生成时对所选发布候选完整检查，缺失、身份变化或失效均拦下写入。独立发布继续从上次发布版叠加选中的规则集和共享变更。
- Xray 按现有优先顺序逐条编译，默认出站放首位，无自动故障转移。原有 DNS 和保护规则保留。dns-module 兜底优先 LC、代理默认出口、稳定顺序中实际使用的代理，无代理时阻断该兜底。未增加地区 DNS 或更改系统 DNS。不自动切换备用出口。

## 存档和对照的边界

- 旧项目没有 retention.json，等同于未授权自动清理，建议保留数为 10，接受 1 至 9999。只有发布有变化、提交成功且 `draft.after_publish()` 完成后，界面才调用 `history.after_publish(folder,result)`。清理失败只报告警告。手动清理复核整份预览，不能只传一个数量。
- 根据完整版本通过校验的 UTC 生成时间排序，旧格式的同秒边界全部保留。额外保留 current 的两项、managed 每项的 version 和 old_version、草稿 base 指向的完整版本及在用备份。清理只识别本工具版本目录和命名匹配、内容摘要可在完整版本核实的冗余备份。未知项跳过，遇到未完成的更新、缺失引用、异常路径、共享文件或损坏的版本时停止。占用按核实过的文件长度求和，未计目录开销和未识别文件。
- 清理在发布锁内重新核对清单和引用。一次只处理一个过期版本，先原子写入 `cleanup.json`，再将整版从 `versions` 重命名为同一文件系统的 `cleanup`。记录绑定目录、文件身份与字节摘要，只有既定删除顺序的剩余部分可继续。待处理时 `pending_cleanup` 为真，`free` 包含剩余数据文件字节，空目录也可重试。移走前中断按新保留策略重新评估。预览、只读摘要和设置本身不续删。未知内容、链接或没有有效清理记录的残缺目录始终保留。
- 出口面板的新核对会清空旧全量诊断。重新只读诊断后，仅在版本、活动项、运行文件和监听进程一致时保留有效比较。脱敏结果的 `checkedUTC` 为最近核对时间，`network.comparedUTC` 只标记有效比较时间。仅有出口核对时 `modes` 只有目标组合，按 `number` 对应 `network.target`。进程标记只在内存比对，不导出。复制不启动诊断或联网。
- `probes.targets(view)` 只分配启用业务和默认去向使用的代理。内置 LC、HOME 保留各自旧站，自建代理优先保留已匹配的精确站点映射，再从内置 HTTPS 列表分配空闲站。无可用站时跳过。不会把任意导入域名、直连或阻断变成请求目标。
- `policy.target_positions` 对照 `policy.indexed_rules` 的展开顺序。仅放行能证明首个可能命中分支是对应无附加条件的精确域名规则的请求。`verify_windows._rule_state` 同时检查生成文件的实际分支和 TUN 前缀。对不确定条件保守跳过。`editor.probe_checks` 标注原行号，`editor.probe_draft` 先对副本求解。复用能安全移动的独立行，混合规则或移动后可能改变简单 DNS 兜底的末行留在原位。确认后仅生成可撤销草稿。
- `verify_windows.establish` 按出口启动独立临时核心，仅含该出站，使用随机凭据和回环监听。仅支持 IP 入口。`Baseline` 将 30 分钟对照与组合 ID、版本、项目及配置摘要、站点分配关联。旧双出口记录不能覆盖新增出口。`compare` 在请求前后核对版本、来源、运行文件、活动项、匹配副本和进程。仅支持当前主 SOCKS，禁用代理环境变量及重试。`verification_ui.guard` 后台只使失效结果退出显示，不会自动联网重测。
- 单路超时、拒绝、缺对照或规则不确定时，保留其他行的结果。对照或实测内重复 IP 的相关行标为无法区分。地址变化须另行确认。`probe_ui.remember` 只保留本进程最近 12 条摘要，含组合、版本、线路、站点及状态，不含 IP。脱敏导出以序号代替出口标签。
- `progress(tag,message)` 只传出口代号和阶段。可选的 `on_ip(tag,ip)` 仅在每项比较通过运行状态复核后向本机界面传递本次实测 IPv4，和对照值分别显示。用户可以点选单个地址复制。地址不写入项目、磁盘日志或 `verification_ui.redacted(app)` 的脱敏结果。关闭程序后内存中的对照及比较记录失效。

## 修订 8.7 的只读切换检查与独立取样

- inbound_check.transition 在首页、入口、核验和组合检查共用。single_core.audit 只核对已生成版本，普通文件配原生开关时同时给出进入和退出步骤。compose.check_transition 仅对与绑定活动普通版摘要相同的已有文件分别核对两种入口，不能返回发布内容。保存、重建和联网仍验证真实运行基线。
- single_core.inspect 限显式打开的切换检查。network_state.read 读取 Windows 表并在子进程内用本次随机密钥计算比较摘要。只对本机同名接口前缀求覆盖，立即丢弃原前缀。与普通基线的摘要仅在内存中按项目位置和父组合隔离，不进日志、诊断、草稿或 PPM 文件。未查证最佳路由、完整 WFP 或应用到达。
- 所有独立取样均要求 GUI 已关 TUN、普通文件、无已知活动隧道、客户端和相关核心已退出、配置的本地代理 TCP 端口无监听。读取不全停止。进程快照按已知程序名保守处理，另一份同名程序也可能阻止取样。启动前取独占互斥，写入标准输入前把自有子进程归入关闭即终止的 Windows Job，确认临时监听的实例和创建时间。每行前后重查，取样期间约每 120 毫秒复查。取消、归属不明或检测到客户端重启会清理自有进程并撤销本轮。检测无法锁住外部应用的启动，取样完成前请保持客户端退出。
- 读取进程、配置、网卡或权限失败不能当作空闲。语法校验和版本查询不转发流量。本机检查和比较既有结果不启动取样核心。

## 修订 8.4 的入口隔离

- `variants.prepare` 只处理已确认活动的普通版。在私有草稿候选中增加一个稳定 ID。`tun_of` 指向普通版，两者共用规则集和线路，不能形成链或多重派生。正常打开不迁移磁盘。`books.check` 严格核对关系。
- `publish.anchors` 校验各版本文件和摘要。`compose.generate` 同时验证运行基线、各版本入口和生成结果，新增版由 `native_tun.project` 按匹配的 Windows 模板构建。`manifest.artifacts` 记录每份文件的原始生成编号、UTC、规则版本及方向。每份快照独立包含完整内容，编号仅供识别。授权和恢复仍依赖真实版本及摘要。
- `publish.plan` 中 `changed` 为本地文件，`eligible` 为可更新的外部副本。首次新增时只允许一个本地变化，外部范围为空。已有 TUN 保护规则优先，新增版按保护、内部 DNS、业务规则排序。旧原生版本在无变化时保留原顺序。`inbound_check.families` 仅读取地址族和适配器状态。
- [生成、开关、处理失败和回退](TUN.md)。旧程序不会识别含新增字段的项目，退回时使用操作前完整备份。

## 修订 8.2 的入口检查

- `inbounds.expectation` 依据 7.25.6 的 `GenInbounds` 和 `BuildInbound` 逐入口推导，仅原生 TUN 与主入口共用嗅探对象。`inbounds.validate` 核对开关、目标协议、仅元数据、排除项、仅路由和 FakeDNS。生成保留原入站对象和全部五条前置保护。两侧都未声明嗅探的旧精简文件原样保留，证据不足时显示未核实。
- `inspect_desktop` 的 `inboundCheck` 按当前活动编号核对唯一 GUID 副本、已绑定生成版和运行文件。只返回固定字段和预定义值。附加 TCP 监听按主进程及创建时间比对。Windows 只读查询该实例的同源前置进程，文件残留不代表正在运行。没有 TCP 监听证据的 TUN 和实际流量保持未核实。检查期间文件变化时撤回本次判断。
- `_rule_state.guardRows` 按入口、网络、端口和已知条件逐条保留无法排除的保护位置。`compare` 仅通过主 mixed 核验已证明安全的 HTTPS 目标，取样和比较都拒绝组播。`network.tunTraffic` 不根据代理请求推断接管。新字段不改变项目、规则集、草稿、绑定或历史的存储格式。

## 修订 8.1 的 HY2 核心选择

- 对照 [GetCoreType](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Manager/AppManager.cs#L666-L675) 和 [CoreStart](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Manager/CoreManager.cs#L179-L188)，仅对配置版本 4 的 HY2 解析本条记录。显式核心优先。SQLite 有列且值为 NULL 才查协议项，未配置时采用 7.25.6 的 Xray 默认值。缺列、非法类型、重复 HY2 选项或未知核心会停止转换。只把合法内部分享中省略的可空属性还原为留空。依据为 [InnerFmt](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Handler/Fmt/InnerFmt.cs#L226-L281) 与 [JsonUtils](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Common/JsonUtils.cs#L112-L128)。
- 添加、刷新、替换、读入分享和生成都经过相同的节点适配器。确认导入 HY2 前重读设置。已存的独立快照仍按已确认出站处理。修改协议设置后按引用逐个复核，保留旧信任记录，遇到冲突时禁止写入。脱敏诊断的 hy2Sources 和 lastHy2Check 只含核心名、依据和字段状态。
- 仅在已核实的 Xray HY2 上识别 [官方编辑窗口](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/ViewModels/AddServerViewModel.cs#L308-L344) 写出的完整隐藏控件默认组合。不修改原记录。其他传输选项、证书、掩码和身份继续独立检查。

## 修订 8 日常兼容

- `nodes.audit` 分项只读比对，输出内部 ID 和预定义类别。`compose.generate(mid=...)` 核对组合实际使用的节点。受影响时只允许用已确认快照诊断加载，标记 `source`，禁止沿用实测结论。正常生成和发布仍检查选中候选的所有实际引用、信任记录和全局防护。
- 对照 v2rayN 7.25.6 的 [HY2 分支](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayOutboundService.cs#L261-L315)，固定版本的 Xray HY2 允许未参与生成的字符串 GrpcMode、XhttpMode。未知非空字段依旧拒绝，含 0 和 false。按方向核对 [带宽继承](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayOutboundService.cs#L515-L550) 和 [Finalmask 覆盖](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayOutboundService.cs#L647-L650)。刷新与添加都需本人确认。
- `publish._only_deletions` 只接受从上版移除零引用规则集后的精确项目。新版本逐字复制上版已校验配置，绑定、历史、其他草稿与待补写进度不变。沿用事务恢复，跳过副本更新和可选自动清理。回退时也要求配置内容完全一致。非此路径仍执行原有生成检查。

## 项目、规则集与版本

- `Draft.project` 和 `Draft.saved` 是内存中的 schema 4 完整项目，分别代表当前编辑及最近生成状态。`rule_sets[sid]` 持有 name、revision、rules、rule_ids、origins、default、domainStrategy 和可选 last_import。新套发布从 1 起，规则内容、顺序、启停、默认出口或策略改变时递增。只改显示名称不会提高内容版本。回退后请连同生成版本及清单一起判断，不能把显示版本号当作全局唯一标识。已绑定且仅在另一版本出现的组合保留其授权与引用版本。工作台用 `publish.rollback(folder,workspace=d)` 在锁内核对草稿、版本指针和旧输出。
- `modes[mid]` 持有 name、rule_set 及 selected。selected 用 LC 和 HOME 分别指向共享的 `nodes[nid]`。稳定 ID、规则行 ID、生成目录 ID 和 v2rayN 导入记录 ID 各自独立。清单核实项目、规则集引用及每个组合最终内容。两个 ID 不同的组合允许生成相同内容。前置 Socks 仅接受空值或 0。
- 旧版项目首次只读投影，按存储根目录稳定派生第一套 ID，保留旧组合和基础节点 ID。首次持久化变换前，`migration.preserve(folder)` 在锁内复制可达的旧版、指针、草稿、绑定、在用备份与保留设置，核验后整目录改名为 `original-v3`。复用前再次核实清单。可用 `migration.verify(path)` 离线检查该原件。只按固定文件名和已校验引用遍历，清单不提供任意读取路径。原件独立于版本清理。不要直接在旧版数据上运行新旧两个写入器。
- 单套交换仍仅使用 `policy.export_rules(draft.p)` 的四个字段，旧导入器继续严格校验。规则集 ID、组合和节点等项目元数据不进入此导出。[PPM 离线方案](PPM.md)另用独立的封装和确认步骤。不提供跨工具执行接口。

## 草稿与更新顺序

1. `d = editor.Draft(folder)` 读取兼容的草稿。`d.select(sid)` 切换，`add_set(name,copy=True)` 独立复制，`rename_set(name)` 和 `drop_set()` 操作当前套。对 `d.p` 深拷贝后调用 `d.change(copy)`。`d.p` 是当前单套编辑视图，禁止当作整版写回。每套内存最多保留 15 步，重开可撤销各套最近的独立编辑。逆向变更记录含当前值摘要，共享节点与规则编辑分开保留。保存时核对当前版本和草稿摘要，拒绝陈旧窗口覆盖。
2. `editor.imported(p,data,name,strategy,mapping,replace,legacy,ident)` 返回候选项目与被识别的旧辅助行。当前工具规则与只读原始来源分开保存，`origins` 记录原序号、原名、原出站、初始映射与导入时间。 `batch(p,selected,visible,action,target)` 只接受可见 ID 的子集。按实际顺序交换可见位置。 `warnings(p)` 和 `preview_domain(p,name,port,network)` 只提示风险，不调用网络，不代替实际内核验证。
3. `nodes.read_text(text,app,data_path,location=loc)` 在显示对话框之前完成一次解析，返回 form、alias、kind、note 和私有 outbound。仅保留本地用户确认的快照，不用分享中的索引绑定原节点。7.25.6 内部分享使用 Base64URL 的单条 ProfileItem。标准 HY2 无 Finalmask 时，只接受入口、身份、SNI、证书等字段唯一匹配的本机原节点。端口缺省按标准 HTTPS 端口处理。订阅、拼接、未知参数、歧义或不受支持的信任设置均不自动兼容。只接受一份 Xray 出站或唯一 proxy 出站。
4. 首次生成写入私有版本目录。 `scan(folder)` 按组合返回 new、found、bound、outdated、drift 及候选。available 排除已授权给其他组合的记录，ambiguous 标记多份命中或同内容的多组合。界面不预选这类候选。 `enroll_many(folder,{mid:index_id},True)` 在用户确认后记录一对一匹配，`unbind(folder,mids,True)` 只解除授权。原生节点、非 GUID、自定义出站、共享文件、重解析点、硬链接、带前置端口或非 Xray 的配置不允许更新。
5. `d.pending()` 返回待确认规则集 ID 与共享变更标记。先 `plan = d.plan(selection={sid}, shared=False)`。从最近生成版出发，仅合入所选规则集及其组合。改绑归目标套，删除原套时须确保无剩余引用。首次生成要包含所需共享节点。仅补写旧副本可传空集合和 False。预览的 creates_version 表示本次需要新版本，changed 为本次生成文件差异，eligible 为确需写入的已授权项，backlog 为此前未写且本次内容未变的项，outstanding 包括本次也发生变化的原欠更新项。node_refs 按实际基础节点列引用范围。
   - 确认后调用 `d.publish(plan,mids,True)`，mids 只决定实际写入哪些副本。锁内复核预览、核心语法、来源、绑定及文件。备份通过后才写 `pending.json`，逐个替换同目录文件并同步指针与剩余草稿。其他套保留未确认内容和撤销点。文件系统无法同时原子替换多个文件，操作中不要重载。
   - 失败优先自动恢复，无法完成时保留中断记录并阻止新发布。`publish.recover(folder,True)` 仍须核对文件现状，遇到外部改动拒绝覆盖。默认完成时刷新工作副本。图形界面在工作线程使用 `refresh=False` 后回到主线程执行 `d.after_publish()`。已授权的自动清理只接受与本次提交完全一致的剩余草稿。
6. `verify_windows.diagnose` 的 loaded 表示本次检查的文件和进程条件均满足。只在已选择的自定义文件、运行配置、主 mixed 进程、版本、语法和全局基线都通过后显示匹配。不会调用重载接口。跨页面切换预览只切换展示对象。工具发布不改变 v2rayN 活动选择。 只读加载诊断基于已发布项目。未提交的另一套草稿不会阻止核对本套已生成的组合。总版本变化须重新建立出口对照。

## 稳定标识和兼容边界

- nodes、rule_sets、modes 以本地 UUID 的 32 位十六进制字符串为键。`put_mode(p,name,{"LC":nid1,"HOME":nid2},mid,rule_set=sid)` 省略 mid 就新建。预设只建议能唯一配对的项目，用户逐行确认。删除仍在引用的节点会失败。来源备注、入口地址与协议不作为网站匹配条件。
- 规则从上到下匹配。目标为 LC、HOME、direct、block，默认 LC 对应原生 proxy。域名、IP、进程拆为有序分支，共享协议、网络、端口、入站条件。ruleType 0 为两者、1 仅路由、2 仅 DNS。保留停用行。未知字段、未映射标签、空表或仅含工具指定的取参及出口检测域名时拒绝发布。只读迁移旧分组和旧规则集 ID，可用旧名称精确识别保留行，旧设置不覆盖。
- 支持 VLESS RAW REALITY Vision、带证书固定的 HY2 TLS，以及单层显式 udphop。保留该版本适用的 MUX、带宽、拥塞、跳跃端口与间隔。未知掩码、跳过验证、链式附加出站和未支持传输停止。只支持完整可检查的链接或单个 Xray 出站。替换和刷新必须独立核实信任材料。
- 需要可核实的 Xray 入站基线。已适配的全局 DNS 根据本地规则构造。独立前置 TUN、未知入站、自定义全配置模板等拒绝发布。监测并不证明全机接管、DNS/IPv6 路径或切换短窗。主动对照暂仅支持 IP 入口，需系统 curl。检测只发往指定 HTTPS 回显站。超时、进程不可读或双出口无法区分均不判通过。
- 每份版本保存在 `versions/<版本>/`，含 project.json、manifest.json 和 import 下按组合 ID 命名的 JSON。current.json 只持有版本指针。managed.json 只记绑定关系和备份标识。文件均为本机私有明文。单实例使用，失败不会自动切换节点。

离线自测运行 `python -B -X utf8 -m unittest -v`，设定 P3_CORE 为同版本核心的绝对路径可包含本地进程测试。真实 Windows 应用矩阵仅在隔离 CI 中执行。
