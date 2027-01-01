# 脱敏记录约定和复跑

**三种证据分开。** `inputs` 是固定的往期文件。`examples28.py` 只在内存中创建模拟数据。未来现场由授权实验人员从可信的受控记录提取匿名字段，需另交独立审核。不要把示例改标成实测。查看器只显示固定进度、模拟检查和操作顺序。

## 离线复核

在解压目录执行。前三行不需要桌面或网络。第四行是今后实验负责人的本地命令，本包没有实测文件。

```powershell
python -I -B -X utf8 test_review28.py
python -I -B -X utf8 desk28.py --json
python -I -B -X utf8 review28.py
python -I -B -X utf8 review28.py workbench.json fixed.json exchange.json
```

- 可只提供首个文件或前两个。后项必须引用前一文件原字节的 SHA-256。`origin=simulation` 和空输入一直显示 `next=workbench`。`consistent` 仅表示约定一致。真实记录最多得到 `next=independent-review`。**任何时候均不会自动验收**，`accepted` 始终为 false。
- `test_review28.py` 检查空输入、三阶段依赖、非法或未知字段、模拟记录边界、108 个单点反例以及交给人工复核的路径。仅在内存中对模拟数据变换元数据以验证解析边界，不输出任何实测凭据。
- `inputs/ordinary.json` 与 `static-custom.json` 来自 [#34 的原程序记录](https://github.com/PT-David/personal-vps/blob/d1bb79a8adf41f86d2b69fc72ffd8ba681924d14/deployments/nat-home-egress/reports/r8.5/README.md)。`01-original.json`、`02-update-A.json` 来自 [#35 的工作台产物](https://github.com/PT-David/personal-vps/blob/b3810b5b486cdd9e46c3a232e350ffbd8c788be7/deployments/nat-home-egress/reports/r8.6/README.md)。只核对原始摘要和有限的已知条件，不运行或模拟 PPM 接收端。不要把 `inputs` 当作现场网卡记录。
- 使用 Python 3.10+，文件为 UTF-8 JSON，每阶段最多 2 MiB。只用本机常规文件。试验内以正整数代替进程、设备、应用、连接、目标地址组和请求编号，按录制顺序建立可复查对应关系。禁止上传地址、域名日志、账号、命令行、令牌、私钥、真实配置和未脱敏快照。仅内部辅助复查，摘要不能证明记录真实性。

## #36 旧连接与恢复时点

- 只允许引用上一帧已经成功的指定连接。工作台重载引用 `specified-sni`。共存的 A 和 B 分别引用各自上一帧的 `-fixed` 或 `-org`。不能拿拒绝、失败、同帧新建、其他目标或已经关闭的连接补位。连接编号、入口、输入、地址组和原应用实例必须相符。
- 仍存活的旧流须保持目的出口和原服务实例。实例键按 PID 和创建时点共同确定。同一端口换进程后不能延续旧流。工作台重载应记录原流关闭，切换 A 时允许 A 的旧流正常结束。关闭不能冒充新实例收包。
- 恢复到普通版时，实例创建必须在重载动作之后或同一毫秒，且不晚于返回观测。关闭开关若产生新实例，该实例同样不能早于关闭动作。相接的进程寿命允许先停后起，不允许重叠。
- 复跑 `test_review28.py` 时分别只传到发生变动的阶段。覆盖 [Work 复审发现的误判](https://github.com/PT-David/personal-vps/pull/31#issuecomment-8257873976)、已关闭流复用、同端口换实例、先后界限和合法关闭。既有 108 个反例保持独立。#36 固定 HY2 先行测量的 A、B、C 与本工具原全量共存场景的编号分开归档，不能互填。

## 实验负责人记录要点

具体字段以 `review28.py`、`matrix_device28.py` 为准。复现测试使用 `examples28.records()` 在内存中展示所需形状。实验仪器另行生成真实记录，不要求日用用户填写。复核器只接受这里的完整参考场景。缺少可恢复环境、协议端点、双栈或 HTTP/3 时，保留分项证据，列明未测，勿冒填。

| 层次 | 约定 |
|---|---|
| 文件 | `isolated-native-evidence` v1。`origin`、匿名实验号 `run`、Windows 版本、GUI 7.25.6、Xray 26.10.10、8.6 或 8.7 ZIP 固定摘要（全程同一包）、PPM 实测版本、阶段与 `previous`。次序为 `workbench → fixed → exchange`。仅接受同一实验、版本和前序原件。单独运行的 PPM 版本为 null |
| 授权与预检 | `controls` 记录授权、控制台、快照、外部看护、收包和直连监测、故障停止。`precheck` 表示分别核过开关两种冲突、过期副本、部分覆盖、端口冲突、额外核心及一次改规则后的两份副本。异常必须先拦下。`operations` 记录实际进入、回切和重载的操作数。预检摘要须附实验室原始依据，任一未知不可填真 |
| 场景 | `case` 逐种协议与故障，`elevation` 记录授权或明确拒绝。时刻均为同一场景内单调毫秒值。`guard` 单列故障、停请求、确认恢复和最迟恢复时刻。`recovery` 记录选普通、重启服务、关开关。`originals` 核对三份普通文件、三绑定和系统恢复。拒绝权限时必须能保留或恢复普通模式 |
| 生命周期 | `timeline` 的 `key` 是 PID 与创建时间对的匿名序号。`fromMs/untilMs` 表示创建与退出。校验进程只能是版本或语法用途，无监听、无转发。服务进程同时最多一个，独立 PPM 单列。`listeners` 分别是主次端口或分配给两应用的端口槽，`ppm.ports` 是该时刻实际在听的子集。须另附独立的各阶段监听证据 |
| 每一观测 | `observations` 依指定顺序记录选中 ID、文件种类和字节匹配、开关、未设前置、核心实例、主次归属、设备归属和地址族。`armed` 只表示原生开关已开，文件仍普通，不发接管请求。`return` 是已选普通且重载后、关开关前的读数。`off` 核实返回，`after` 正常关闭后再查。故障发生后不再发验证请求 |
| 系统对照 | `system` 每项为相对可信初态的判定。`expected-native` 仅允许预先定义且已观察到的变更。设备、地址、IPv4/IPv6 路由、DNS、WFP 分开核实。代理、防火墙、保护服务须保持基线。网卡标记或开关不足以认定实际设备归属 |
| 应用请求 | `receipts` 中 `id` 为测试关联号。`connection` 对应流，`old` 标识旧连接。新旧分开。`appImage/appInstance` 用于核对同程序不同实例。`addressGroup=1` 的名称对照全部使用同一受控 IPv4，组 2 为受控 IPv6。`input` 区分域名、SNI、HTTP Host、无名、DNS、UDP、H3。`decision` 要区分命中指定和使用默认 |
| 证据对应 | 本机受控编号须与 `clientRef/pathRef` 相同。实际投递时 `serverRef/receiverRef` 具有相同编号，收到且回显一次，禁止越过或重复。涉及 DNS 的 `dnsRef` 必须对应同一请求。窗口内无到达时相应接收编号与计数为 0，配合阻断决策、正对照和观察窗口核对。`upstreams` 统计成功的上游投递，不含失败的尝试次数。`interfaceOwner` 正数只适用于无代理应用 C 的设备证据。拒绝或断开时只表示对应观察路径，不能推断已投递 |
| 协议 | `protocol` 需由受控服务端确认。HY2-hop 要求同一流持续有回执、观察到至少两个上游端口，HTTP/3 需要完整响应。UDP 443 阻断保持，另用受控允许端口。四出口样例使用四个合成 VLESS 接收端。没有独立端点不能声称端到端通过 |
| 共存 | A、B 必须同程序、不同应用实例和端口。PPM 独立进程无 TUN，不得有回灌、全局排除或重复投递。切 A 保持 B 原连接，A 旧连接可关闭或留在旧线路。切工作台改用相反业务规则的另一组合，A/B 保持。在 `stop-A` 后独立复原 A 才测上游不可用。`imported/update` 仅在导入阶段引用原始文件摘要。后续受控域名应在实验端解析，勿对公众域名发测试请求 |

历史证据和本工具都不能证明全机防漏。没有外部独立网络观测时停留在待验。
