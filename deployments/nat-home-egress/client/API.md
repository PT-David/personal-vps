# P3D.4.3 本机接口

Python 3.10+ 标准库。调用者在本机持有私有对象。没有 HTTP 服务、遥测、密钥上传或后台切换。默认存储根目录由 `common.DEFAULT` 指定。只向错误提示或日志传递 `common.reason(exc)` 和 `verify_windows.diagnose` 的结果，不记录异常原文、路径、子进程输出、项目对象或网络响应。本机界面可显示当前安装位置和用户选中的节点别名。

| 模块 | 输入、输出与边界 |
| --- | --- |
| sources | `discover(running_only=True)` 枚举运行位置，空结果再检查常见目录，`location(folder,data,core)` 返回绝对位置字典。用 `check_version(loc)` 限定 v2rayN 7.25.6 与 Xray 26.10.10（701af60）。`profiles(data,ids)`、`routes(data,id)` 按源 ID 读 SQLite，省略 ID 仅列目录。后者指定 ID 时返回原规则与有效域名策略。data 是 Path。 |
| policy | `project()` 新建 schema 3 项目，调用者传入 location。规则导出只含 schema、default、domainStrategy、rules。见 [最小示例](example-rules.json)，不要用示例替换原白名单。导入先 `import_plan(data,legacy_names)` 预览保留行及旧辅助项，再 `import_rules(rows,mapping,logical)` 明确映射。logical 仅用于本工具导出。单独的协议锁定规则不支持。 |
| nodes | `from_profile(row,app)` 或 `from_text(text,app,data_path)` 生成单个出站。用 `candidate(outbound,group,alias,source)` 构造候选，`changes(old,new)` 返回脱敏类别，获得本地确认后 `put(project,entry,nid,confirmed)` 返回节点 ID。刷新用原 IndexId，替换保留本地 ID，别名不参与路由。 |
| compose | `generate(project)` 返回组合 ID 到完整私有配置的映射。重新读取所用源节点和全局入站，不使用当前普通节点的网页路由或其他代理出站。未匹配流量使用第一个出站。无自动回退。 |
| publish | `save(project,folder,preview=True)` 只做准备与语法检查。关闭预览后原子发布，返回 changed、removed、rules、published。`current(folder)` 返回版本目录、项目和清单。清单摘要仅用于本地完整性和变化检查。`rollback(folder)` 检查后切回上版。 |
| publish | `copies(folder,mid)` 查找完全匹配的自定义文件。`enroll(folder,mid,index_id,confirm=True)` 登记单个副本。`apply(folder,mid,confirm=True,restore=False)` 仅替换已确认且未漂移的 GUID 副本，返回是否实际替换。restore 使用该副本前一备份。不能直接写运行文件或 GUI 数据库。 |
| verify_windows | `diagnose(folder,loc)` 返回 schema、steps、modes、generatedUTC、network，部分项目在未生成时省略。modes 逐项包含序号、匹配副本数、绑定状态、加载证据和出口状态。`inspect_mode(folder,mid)` 在本机核对活动类型、绑定 ID、文件、运行记录和规则，含本地别名，不能直接导出。`establish(folder,mid,progress=None)` 只返回内存中的 Baseline，含时间、两个出口、组合 ID、版本 ID、项目摘要和配置摘要。`compare(folder,mid,baseline,progress=None,*,on_ip=None)` 返回按出口分类的结果。 |
| history | `summary(folder)` 只读统计。`preview(folder,keep=None)` 在锁内生成含核对标记的预览。`cleanup(folder,plan,confirm=True)` 只处理这次确认的范围，返回 versions、backups、freed 实际移除数和字节数。`configure(folder,plan,enabled,confirm=True)` 仅保存确认的保留设置。`disable(folder)` 关闭自动清理。 |

## 存档和对照的边界

- 旧项目没有 retention.json，等同于未授权自动清理，建议保留数为 10，接受 1 至 9999。只有发布有变化、提交成功且 `draft.after_publish()` 完成后，界面才调用 `history.after_publish(folder,result)`。清理失败只报告警告。手动清理复核整份预览，不能只传一个数量。
- 根据完整版本通过校验的 UTC 生成时间排序，旧格式的同秒边界全部保留。额外保留 current 的两项、managed 每项的 version 和 old_version、草稿 base 指向的完整版本及在用备份。清理只识别本工具版本目录和命名匹配、内容摘要可在完整版本核实的冗余备份。未知项跳过，遇到未完成的更新、缺失引用、异常路径、共享文件或损坏的版本时停止。占用按核实过的文件长度求和，未计目录开销和未识别文件。
- 清理在发布锁内重新核对清单和引用。一次只处理一个过期版本，先原子写入 `cleanup.json`，再将整版从 `versions` 重命名为同一文件系统的 `cleanup`。记录绑定目录、文件身份与字节摘要，只有既定删除顺序的剩余部分可继续。待处理时 `pending_cleanup` 为真，`free` 包含剩余数据文件字节，空目录也可重试。移走前中断按新保留策略重新评估。预览、只读摘要和设置本身不续删。未知内容、链接或没有有效清理记录的残缺目录始终保留。
- 出口面板的新核对会清空旧全量诊断。重新只读诊断后，仅在版本、活动项、运行文件和监听进程一致时保留有效比较。脱敏结果的 `checkedUTC` 为最近核对时间，`network.comparedUTC` 只标记有效比较时间。仅有出口核对时 `modes` 只有目标组合，按 `number` 对应 `network.target`。进程标记只在内存比对，不导出。复制不启动诊断或联网。
- 只读诊断和打开验证窗口不请求公网。只有用户主动建立对照或比较时联网。建立对照用两个独立的临时 Xray，允许普通节点活动。比较前检查对照属于同一组合和同一生成版、未超过 30 分钟且两个出口可区分。再检查规则优先级、当前自定义配置 ID、文件内容和主监听进程。每次请求前后核对运行状态。切换组合、修改项目、重新发布或过期后需重建。
- `policy.target_positions` 用编译后的前两个有效分流分支严格核对两个独立域名和出口，允许顺序互换。`editor.probe_checks` 映射回未筛选的原始行号，`editor.probe_draft` 在副本上拟定调整并复用同一检查。仅移动独立、已启用且没有附加限制的正确条目。混合规则原地保留，必要时补充仅用于分流的专用规则。若移动末尾规则会改变简单 DNS 的默认解析方式，保留末条。只有用户确认才写可撤销草稿，发布仍需另行确认。
- `progress(tag,message)` 只传出口代号和阶段。可选的 `on_ip(tag,ip)` 仅在每项比较通过运行状态复核后向本机界面传递本次实测 IPv4，和对照值分别显示。用户可以点选单个地址复制。地址不写入项目、磁盘日志或 `verification_ui.redacted(app)` 的脱敏结果。关闭程序后内存中的对照及比较记录失效。

## 草稿与更新顺序

1. `editor.Draft(folder)` 从上次生成版和兼容的 `draft.json` 初始化。先深拷贝 `draft.p`，确认编辑后调用 `change(copy)`，用 `undo()` 撤销。内存保留最多 15 步，落盘保留上一步。编辑前核对版本指针和草稿摘要，拒绝陈旧窗口覆盖其他修改。原 schema 3 项目只在内存补充稳定的 `rule_ids` 和 `origins`，下一次主动保存时才写入。原规则 id 即使缺失或重复也保持原样。
2. `editor.imported(p,data,name,strategy,mapping,replace,legacy,ident)` 返回候选项目与被识别的旧辅助行。当前工具规则与只读原始来源分开保存，`origins` 记录原序号、原名、原出站、初始映射与导入时间。 `batch(p,selected,visible,action,target)` 只接受可见 ID 的子集。按实际顺序交换可见位置。 `warnings(p)` 和 `preview_domain(p,name,port,network)` 只提示风险，不调用网络，不代替实际内核验证。
3. `nodes.read_text(text,app,data_path)` 在显示对话框之前完成一次解析，返回 form、alias、kind、note 和私有 outbound。仅保留本地用户确认的快照，不用分享中的索引绑定原节点。7.25.6 内部分享使用 Base64URL 的单条 ProfileItem。标准 HY2 无 Finalmask 时，只接受入口、身份、SNI、证书等字段唯一匹配的本机原节点。端口缺省按标准 HTTPS 端口处理。订阅、拼接、未知参数、歧义或不受支持的信任设置均不自动兼容。只接受一份 Xray 出站或唯一 proxy 出站。
4. 首次 `publish.save` 仅写版本目录。 `scan(folder)` 按组合返回 new、found、bound、outdated、drift 及候选。 `enroll_many(folder,{mid:index_id},True)` 在用户确认后记录一对一匹配，`unbind(folder,mids,True)` 只解除授权。原生节点、非 GUID、自定义出站、共享文件、重解析点、硬链接、带前置端口或非 Xray 的配置不允许更新。
5. 再次生成前先 `plan(p,folder)`，列出改动、移除、规则影响和 eligible。确认后将原预览和选定集合传给 `update(p,folder,plan,mids,True)`。锁内复核版本、节点、全局设置、绑定和目标文件。所有备份完成并校验后写 `pending.json`，再逐个同目录替换。文件系统不支持多文件同时原子切换。更新期间不要重载。失败先恢复，若无法恢复则保留日志并阻止新发布。 `recover(folder,True)` 仍须核对来源、备份和文件现状，遇到外部改动拒绝覆盖。成功后调用 `draft.after_publish()`。未选中的绑定下次仍可单独更新。
6. `verify_windows.diagnose` 的 loaded 表示本次检查的文件和进程条件均满足。只在已选择的自定义文件、运行配置、主 mixed 进程、版本、语法和全局基线都通过后显示匹配。不会调用重载接口。跨页面切换预览只切换展示对象。工具发布不改变 v2rayN 活动选择。

## 稳定标识和兼容边界

- nodes、modes 以本地 UUID 的 32 位十六进制字符串为键。`put_mode(p,name,{"LC":nid1,"HOME":nid2},mid)` 省略 mid 就新建。预设按唯一匹配的类型创建。删除仍在引用的节点会失败。来源备注、入口地址与协议不作为网站匹配条件。
- 规则从上到下匹配。目标为 LC、HOME、direct、block，默认 LC 对应原生 proxy。域名、IP、进程拆为有序分支，共享协议、网络、端口、入站条件。ruleType 0 为两者、1 仅路由、2 仅 DNS。保留停用行。未知字段、未映射标签、空表或仅含工具指定的取参及出口检测域名时拒绝发布。只读迁移旧分组和旧规则集 ID，可用旧名称精确识别保留行，旧设置不覆盖。
- 支持 VLESS RAW REALITY Vision、带证书固定的 HY2 TLS，以及单层显式 udphop。保留该版本适用的 MUX、带宽、拥塞、跳跃端口与间隔。未知掩码、跳过验证、链式附加出站和未支持传输停止。只支持完整可检查的链接或单个 Xray 出站。替换和刷新必须独立核实信任材料。
- 需要可核实的 Xray 入站基线。已适配的全局 DNS 根据本地规则构造。独立前置 TUN、未知入站、自定义全配置模板等拒绝发布。监测并不证明全机接管、DNS/IPv6 路径或切换短窗。主动对照暂仅支持 IP 入口，需系统 curl。检测只发往指定 HTTPS 回显站。超时、进程不可读或双出口无法区分均不判通过。
- 每份版本保存在 `versions/<版本>/`，含 project.json、manifest.json 和 import 下按组合 ID 命名的 JSON。current.json 只持有版本指针。managed.json 只记绑定关系和备份标识。文件均为本机私有明文。单实例使用，失败不会自动切换节点。

离线自测运行 `python -B -X utf8 -m unittest -v`，设定 P3_CORE 为同版本核心的绝对路径可包含本地进程测试。真实 Windows 应用矩阵仅在隔离 CI 中执行。
