# VPS 实测证据索引

这里保存 R01–R07-D 的公开脱敏观测记录、当时的参考摘要和可离线复算的分析脚本。线路使用 CS、YT、TW 等简称。凭据、真实地址和端口、身份信息及私有附件引用不随包发布。端口列使用可在本批归档内关联的替代值。时间戳、应用字节数、时延、速率、状态和采样计数供复算使用。归档只含结构化记录及内层结果 ZIP。

| 轮次 | 下载 | 可核对的数据与边界 |
| --- | --- | --- |
| R01 | [R01.zip](R01.zip) | CS、YT Windows 原始分组 CSV 和 VPS 被动采样记录。可复算客户端各组秒数、速率和失败。 |
| R01-B | [R01-B.zip](R01-B.zip) | Windows A1/B/A2 分组、VPS 采样及 CS/YT 观察窗口。包含当时的相位对齐和 VPS 摘要。 |
| R02 | [R02.zip](R02.zip) | Windows 主动 TCP、路径和 DNS 表，CS/YT 测量日志、TW 参考、VPS 资源与路径观测。CS 包头仅保留结构化摘要。 |
| R03 | [R03.zip](R03.zip) | 11 月 25 日台北时间四个 Windows 窗口及对应 VPS 记录。名义 19 点窗口实际于 20:15 启动。ICMP 和 TCP 有各自的采样数，部分成功 TCP 行缺少连接用时。 |
| R04 | [R04.zip](R04.zip) | 初次实测、抓包启动失败和抓包复查的 Windows 应用测量及配套 VPS 记录、VPS TCP 包头。前两次没有 Windows 包头文件，复查的 Windows 包头 CSV 只有列名。复算得到 0 条 Windows TCP 包头记录、0 对匹配流，无法做双端包级归因。 |
| R05 | [R05.zip](R05.zip) | 主轮及定向复查的 Windows TCP/UDP CSV、CS/YT 试次日志、基线与摘要。缺失或不完整的试次保留原状态。 |
| R06 | [R06.zip](R06.zip) | 12 月 1 日午间首测、午间重跑、18 点、21 点首测和 21:17 重跑共五次。每次目录保留 Windows ZIP、CS/TW VPS JSONL 和参考摘要。午间首测与晚高峰首测在 B1 中断，两个重跑分别是新一轮。 |
| R07 | [R07.zip](R07.zip) | Windows 逐请求、切换阶段、逐秒表和原结果 ZIP，TW 目标实际接收日志与 CS/TW 同期采样。可重算双向容量和恢复，Brutal 候选状态为未通过核验。 |
| R07-B | [R07-B.zip](R07-B.zip) | HY2／VLESS 同一 TW 目标首轮、VLESS 应用层上传限速 A1／B／A2 补测。包含 Windows 逐请求与下载进度、TW 实际接收进度、CS／TW 同期采样和脱敏协商记录。 |
| R07-C | [R07-C.zip](R07-C.zip) | 首次 A1 中断结果和修正版 A1/C1/C2/A2，Windows 逐请求、下载进度、候选确认，TW 写出回执、认证和 CS 脱敏元组的对应，CS/TW 同期接口记录。 |
| R07-D | [R07-D.zip](R07-D.zip) | 0/7 生效核验、首轮下行和固定 TW IPv4 带载补测。含各阶段新会话关联、两份 Windows 原结果、TW 回执及 CS/TW 同窗采样。 |

## R06 合并表

`window` 列保留来源。可直接查看 [分组](r06/groups.csv)、[请求](r06/requests.csv)、[逐秒](r06/series.csv)、[线路核验](r06/routes.csv) 和 [客户端路径证据](r06/witness.csv)。吞吐和首字节延迟的读法遵循各行状态及可用性。完整窗口的参考指标见 [调优交接](../README.md)。

## R07 直接查看

[逐请求](r07/requests.csv) · [切换阶段](r07/stages.csv) · [线路核验](r07/routes.csv) · [逐秒](r07/series.csv) · [完整回报](../results/R07.md)

## R07-B 直接查看

首轮 [请求](r07b/screen/requests.csv)、[分组](r07b/screen/groups.csv)、[下载进度](r07b/screen/series.csv)、[核心预检](r07b/screen/preflight.csv)、[出口核验](r07b/screen/routes.csv)。限速补测 [请求](r07b/limit/requests.csv)、[分组](r07b/limit/groups.csv)、[下载进度](r07b/limit/series.csv)。[快速复测 ZIP](r07b/R07B-Quick-Windows.zip) 可在 Windows 本地运行。[完整回报](../results/R07-B.md)

## R07-C 直接查看

[逐请求](r07c/requests.csv) · [分组](r07c/groups.csv) · [下载进度](r07c/series.csv) · [候选与恢复](r07c/candidate.csv) · [出口核验](r07c/routes.csv) · [报告](../results/R07-C.md)

## R07-D 直接查看

主测 [逐请求](r07d/requests.csv)、[分组](r07d/groups.csv)、[候选字段](r07d/candidate.csv)。补测 [逐请求](r07d/load/requests.csv)、[分组](r07d/load/groups.csv)、[进度](r07d/load/series.csv)、[出口](r07d/load/routes.csv)。[完整报告](../results/R07-D.md)

## 离线复算

使用 Python 3.10 或更新版本，只用标准库。在仓库根目录运行以下命令。`--output` 可选，指定后会保存逐轮报告。

```bash
python3 network-tuning/evidence/recompute.py all
python3 network-tuning/evidence/recompute.py R06 --output ./recomputed
python3 network-tuning/evidence/recompute.py R07 --output ./recomputed
python3 network-tuning/evidence/recompute.py R07-B --output ./recomputed
python3 network-tuning/evidence/recompute.py R07-C --output ./recomputed
python3 network-tuning/evidence/recompute.py R07-D --output ./recomputed
```

R06 对五次原始记录各自重算，并逐项比较五份参考摘要。五张合并 CSV 也和各窗口源记录逐行核对。R07 独立读取每笔目标回执和 VPS 同窗样本，重算主试次后与整份摘要对照，并比对四张 CSV 与 Windows ZIP。R07-B 分别匹配首轮和补测完整参考、逐组 VPS 采样摘要及展示用 CSV。R07-C 独立核对首包与重跑，复算配对速率、停顿、VPS 同期窗口和 TW 认证元组关联。R07-D 将首轮下行与带载补测独立复算，逐项对照核验应答、TW 应用字节、CS/TW 同窗和短请求重叠证据，并校验两批展示 CSV。早期轮次重跑相应的现存分析器及 R03 路径概要，原有摘要随包保留便于对照。历史任务结论、现场判断和回退见 [公开 Page 副本](../PAGE.md)。
