# P3D.2 本机接口

Python 3.10+ 标准库。调用者在本机持有私有对象。没有 HTTP 服务、遥测、密钥上传或后台切换。默认存储根目录由 `common.DEFAULT` 指定。只向界面或日志传递 `common.reason(exc)` 和 `verify_windows.diagnose` 的结果，不直接展示异常、路径、子进程输出、项目对象或网络响应。

| 模块 | 输入、输出与边界 |
| --- | --- |
| sources | `discover()` 枚举候选，`location(folder,data,core)` 返回绝对位置字典。用 `check_version(loc)` 限定 v2rayN 7.25.6 与 Xray 26.10.10（701af60）。`profiles(data,ids)`、`routes(data,id)` 按源 ID 读 SQLite，省略 ID 仅列目录。后者指定 ID 时返回原规则与有效域名策略。data 是 Path。 |
| policy | `project()` 新建 schema 3 项目，调用者传入 location。规则导出只含 schema、default、domainStrategy、rules。见 [最小示例](example-rules.json)，不要用示例替换原白名单。导入先 `import_plan(data,legacy_names)` 预览保留行及旧辅助项，再 `import_rules(rows,mapping,logical)` 明确映射。logical 仅用于本工具导出。单独的协议锁定规则不支持。 |
| nodes | `from_profile(row,app)` 或 `from_text(text,app)` 生成单个出站。用 `candidate(outbound,group,alias,source)` 构造候选，`changes(old,new)` 返回脱敏类别，获得本地确认后 `put(project,entry,nid,confirmed)` 返回节点 ID。刷新用原 IndexId，替换保留本地 ID，别名不参与路由。 |
| compose | `generate(project)` 返回组合 ID 到完整私有配置的映射。重新读取所用源节点和全局入站，不使用当前普通节点的网页路由或其他代理出站。未匹配流量使用第一个出站。无自动回退。 |
| publish | `save(project,folder,preview=True)` 只做准备与语法检查。关闭预览后原子发布，返回 changed、removed、rules、published。`current(folder)` 返回版本目录、项目和清单。清单摘要仅用于本地完整性和变化检查。`rollback(folder)` 检查后切回上版。 |
| publish | `copies(folder,mid)` 查找完全匹配的自定义文件。`enroll(folder,mid,index_id,confirm=True)` 登记单个副本。`apply(folder,mid,confirm=True,restore=False)` 仅替换已确认且未漂移的 GUID 副本，返回是否实际替换。restore 使用该副本前一备份。不能直接写运行文件或 GUI 数据库。 |
| verify_windows | `diagnose(folder,loc)` 返回 schema、steps、modes、generatedUTC、network，部分项目在未生成时省略。modes 逐项包含序号、匹配副本数、托管状态、加载证据和出口状态。主动 `establish(folder,mid)` 返回仅内存使用的时间、IP 对照与项目版本，严禁导出。`compare(folder,mid,baseline)` 仅返回按出口分类的对照结果。 |

## 稳定标识和兼容边界

- nodes、modes 以本地 UUID 的 32 位十六进制字符串为键。`put_mode(p,name,{"LC":nid1,"HOME":nid2},mid)` 省略 mid 就新建。预设按唯一匹配的类型创建。删除仍在引用的节点会失败。来源备注、入口地址与协议不作为网站匹配条件。
- 规则从上到下匹配。目标为 LC、HOME、direct、block，默认 LC 对应原生 proxy。域名、IP、进程拆为有序分支，共享协议、网络、端口、入站条件。ruleType 0 为两者、1 仅路由、2 仅 DNS。保留停用行。未知字段、未映射标签、空表或仅测试行拒绝发布。只读迁移旧分组和旧规则集 ID，可用旧名称精确识别保留行，旧设置不覆盖。
- 支持 VLESS RAW REALITY Vision、带证书固定的 HY2 TLS，以及单层显式 udphop。保留该版本适用的 MUX、带宽、拥塞、跳跃端口与间隔。未知掩码、跳过验证、链式附加出站和未支持传输停止。只支持完整可检查的链接或单个 Xray 出站。替换和刷新必须独立核实信任材料。
- 需要可核实的 Xray 入站基线。已适配的全局 DNS 根据本地规则构造。独立前置 TUN、未知入站、自定义全配置模板等拒绝发布。监测并不证明全机接管、DNS/IPv6 路径或切换短窗。主动对照暂仅支持 IP 入口，需系统 curl。检测只发往指定 HTTPS 回显站。超时、进程不可读或双出口无法区分均不判通过。
- 每份版本保存在 `versions/<版本>/`，含 project.json、manifest.json 和 import 下按组合 ID 命名的 JSON。current.json 只持有版本指针。managed.json 只记托管关系和备份标识。文件均为本机私有明文。单实例使用，失败不会自动切换节点。

离线自测运行 `python -B -X utf8 -m unittest -v`，设定 P3_CORE 为同版本核心的绝对路径可包含本地进程测试。真实 Windows 应用矩阵仅在隔离 CI 中执行。
