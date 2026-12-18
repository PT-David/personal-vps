# P3B 单一规则源与手动双出口切换
> 这是首次 P3B 交付记录。用户报告旧批处理在 Windows 启动失败，本版客户端已改为 P3D.2 本地规则编辑器。以[当前说明](../client/README.md)为准。

**云端完成工具、离线校验及双出口实测。Windows 导入和端到端验收待完成。** 依据 main `8714e81` 的 [任务书](../CURRENT_TASK.md)。交付 [Windows 工具包](../P3D2-Windows.zip)、[可审阅源码与操作说明](../client/README.md)、[中立域名示例](../client/example-rules.json)。没有修改原四条线路、其他节点、Windows 规则或服务器网站名单。

## 依据与设计

用户报告 Windows 原生规则已经让 ip-api.com 命中 LC、ipinfo.io 命中 HOME。v2rayN 7.25.6 的 [路由生成器](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Services/CoreConfig/V2ray/V2rayRoutingService.cs) 把其他节点备注转换为动态出站，无法解析时可能返回 proxy。只换活动节点不能保证另一具名出站同步切协议。维护两份完整 GUI 规则还会产生两套可漂移的网站列表。因此保留 GUI 作为唯一主本，在 Windows 本地编译为独立的完整 Xray 快照。固定 LC 和 HOME 的第一段同步选择 HY2 或 VLESS，第三种模式见 [P3C](P3C.md)。第二段沿用 HOME VLESS。

[规则保存及导出实现](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/ViewModels/RoutingRuleSettingViewModel.cs) 顺序遍历内部列表，全选导出会清除 ID 并转为 camelCase。工具按该版本 SQLite 模型读取已保存的顺序、标记和备注，只读打开 guiNDB.db，不写回。支持把 GUI 全选导出与数据库逐条比较。只使用本地已验证的客户端配置和节点材料，不从公开仓库取凭证。

1. 基准取原生普通 HY2 当前正常运行的 Xray JSON，先读入内存。其余三个节点由各自“导出所选完整配置”提供主出站。核对 GUI 中的类型、唯一备注、身份、入口、传输及信任参数。缺失、重名、改名、未知字段、默认回退造成的映射差异或配置不一致时拒绝发布。固定模式拒绝带跳跃的源节点。
2. 按 GUI 行顺序把 Domain、IP、Process 分成依次匹配的 OR 分支，各自保留共享端口、网络、协议和入站约束。忽略禁用的行，DNS 专用行不生成普通路由。将 HOME 的原有节点备注映射到 HOME，普通出口保留 proxy，直连与阻断保留 direct 和 block。检查原生运行配置中能唯一复原这段规则，生成结果使用稳定标签。只有注释、空有效列表、缺 HOME 或无法解释的规则不发布。
3. 保留 DNS、TUN 入站、IPv6、嗅探、控制面阻断、必要 DNS 路由、默认 proxy 顺序和系统保护。DNS 依赖新鲜的原生基准，未自行构建另一份名单。遇不兼容的自定义模板、额外出站或均衡器先停下。三套配置的路由相同，不做健康检查、重试到其他出口或自动选择。
4. 发布前逐份用同版 Xray 检查。私有目录保存内容摘要、规则哈希、版本和上一批模式，文件就绪后原子更新当前版本指针。预览、失败保留旧版、校验后回滚均有测试。版本指针不控制 GUI。[自定义导入](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Handler/ConfigHandler.cs) 复制到新文件，[运行时生成](https://github.com/2dust/v2rayN/blob/7.25.6/v2rayN/ServiceLib/Handler/CoreConfigHandler.cs) 再把选中副本复制到运行目录。首次及每次重新同步或回滚后需手动导入、选中并检查当前副本。日常只需单选已导入的智能组合。旧连接可能中断。

## 已测试

采用用户当前核心同一提交 `701af60` 的 Linux amd64 临时客户端。将交付的生成函数与 LC 已验证的实际私有出站结合，使用合成 GUI 规则、独立回环入站，连接真实 CS 公网入口。对照同一轮 LC 与 HOME 地址，以下各模式中两站同时发起 HTTPS 请求。

| 模式 | www.cloudflare.com | api.ipify.org | 仅破坏家宽测试身份 |
| --- | --- | --- | --- |
| 固定 HY2 | LC | HOME | LC 正常，HOME 无有效响应 |
| 固定 VLESS | LC | HOME | LC 正常，HOME 无有效响应 |
| HY2 跳跃 | LC | HOME | LC 正常，HOME 无有效响应 |

本轮只在临时客户端更改错误身份。第二段断开与回环故障的既有证据分别见 [P2](P2.md) 和 [P2.5](P2.5.md)。原四条固定线路在新增服务启动和重启时均保持可用。没有强制中断生产出口。

从 client 运行 `python -B -m unittest -v`，设置 `P3_CORE` 指向同提交的 Xray。七项测试通过，覆盖规则新增、修改、顺序、删除、禁用、字段拆分、身份与证书、模板不兼容、只读 SQLite、合成链接、三模式真实核心检查、失败原子性及独立回滚。临时数据库与模拟运行文件对照无变化。未读取用户 Windows 数据库。

## Windows 待验与建议

安装步骤及一次性核查见 [客户端指南](../client/README.md)。本地固定节点资料、DNS 和原生运行结构需通过工具校验，若不兼容则保持原状态。实际 GUI 导入、系统代理和 TUN 的接管、DNS 与 IPv6 路径、浏览器 DoH、切换过程中及程序退出时的防漏尚未验证。无法据云端回环结果宣称用户侧安全验收完成。没有进入 P4。
