# 修订 6 试用核对说明

关联 #16。先按 [PR #15 的修复记录](https://github.com/PT-David/personal-vps/pull/15#issuecomment-8175454165) 单独修正四类判断，再从 `562f936fc7c907f1a66bea5d8d048239f62b2dc8` 改版。[复审反例表](ACCURACY.md) 与原始修订 5 均保留。未变更数据格式、用户命名、绑定或发布流程。以本次 PR 头提交的作业结果为准，等待独立复核。

## 运行截图

全部取自 Linux 上实际运行的 ZIP 内 Tk 窗口，使用 Xvfb、Noto Sans CJK SC、合成项目和模拟客户端。相同目标、窗口尺寸及 Tk 100% 模拟缩放。中间一版可单独核对准确性修复与排版改动。预览窗口没有请求域名对应站点。

| 同一场景 | 原版 5 | 准确性修订 5.1 | 改版 6 |
|---|---|---|---|
| 预插第 4 条，TCP 443 | [旧布局](examples/r6/before/tcp.png) | [修复基线](examples/r6/corrected/tcp.png) | [仅调整前缺信息](examples/r6/after/tcp.png) |
| VLESS 与跳跃 HY2 | [旧布局](examples/r6/before/protocol.png) | [修复基线](examples/r6/corrected/protocol.png) | [只有协议和跳跃不同](examples/r6/after/protocol.png) |

**试匹配**　改版前和改版后均为 900×580。

修订 5 的首屏同时显示多次结论和判断过程。
![修订 5 试匹配](examples/r6/before/tcp.png)

修订 6 先说改完预计走家宽，再按调整前后标明依据和未保存状态。
![修订 6 试匹配](examples/r6/after/tcp.png)

**组合比较**　改版前和改版后均为 900×580。

修订 5 要在两个滚动区里查找差异。
![修订 5 比较](examples/r6/before/protocol.png)

修订 6 在同一张表对齐两个组合，淡蓝色和“不同”文字同时标出变化。
![修订 6 比较](examples/r6/after/protocol.png)

## 交付包场景记录

| 实际操作 | 预期及重放结果 |
|---|---|
| [筛选，940×630](examples/r6/after/filter.png) | 选日常的智能 VLESS，六条按顺序为两个精确检测域名分别去莱卡云与家宽、UDP 443 阻断、私有 IP 直连、私有域名直连、兜底莱卡云。筛选后只显示第 1、2 条。 |
| [TCP 443](examples/r6/after/tcp.png) | 在全表第 4 条预插 full:news.example.org 去家宽。原结果缺解析 IP 和地理库，新结果命中第 4 条，未保存。 |
| [UDP 443](examples/r6/after/udp.png) | 第 3 条已阻断，第 4 条不会执行。 |
| [反向变化](examples/r6/after/reverse.png) | 预览停用第 2 条。原第 2 条命中家宽，仅调整后不确定。 |
| [协议](examples/r6/after/protocol.png) | 两组合均命中第 2 条去家宽，VLESS 关闭跳跃、HY2 开启跳跃。 |
| [A 和 B](examples/r6/after/ab.png) | example.org 命中两侧首条，A 去家宽，B 去莱卡云。两侧的 VLESS 基础节点配对相同。 |
| [A 与自身](examples/r6/after/same.png) | 相同结果合并展示，未标出虚假差异。 |
| [单侧未知](examples/r6/after/unknown.png) | 左侧日常缺解析 IP 和库，右侧 A 仍能确定家宽。 |
| [长名称，760×515](examples/r6/after/narrow.png) | 保留名称和原始标点，长文字换行，标题和返回常驻，共用一个纵向滚动区。 |

[125% 预览](examples/r6/after/preview-125.png) 和 [150% 宽窗比较](examples/r6/after/wide-150.png) 同样来自交付包。Tk scaling 调整为 96×倍数/72，沿用像素字体。三档均重放上述九个场景。原生 Windows 程序回归与 Tk 缩放模拟分别记录，不推断用户实体多屏 DPI、输入法或真实运行状态。

## 在隔离环境复跑

在 Linux 临时目录使用带 Tk 的 Python 3.10+、Xvfb、xauth、ImageMagick 的 import、Noto Sans CJK SC。将 P3_CORE 设为已核验的 Xray 26.10.10（701af60）绝对路径。从 `deployments/nat-home-egress/client` 执行。只用可信的同一提交及下列固定哈希。

```bash
set -eu
python3 -B ../tests/bundle.py
out=$(mktemp -d)
capture_trial() {
    xvfb-run -a -s '-screen 0 1280x840x24' python3 -I -B -X utf8 ../tests/screens16.py "$@"
}
r6=854939eda4aa41be4feecf8367e303621a3b299dcd4d7ebf2907b27e76f52818
capture_trial trials/Workbench-r5.zip "$out/before"
capture_trial trials/Workbench-r5.1.zip "$out/corrected" --sha256 ceb18bb93fcf3de7b758b4f65c5c2386204698263fbd792cd78457f41c19c092
capture_trial trials/Workbench-r6.zip "$out/after" --sha256 "$r6"
capture_trial trials/Workbench-r6.zip "$out/medium" --sha256 "$r6" --scale 125
capture_trial trials/Workbench-r6.zip "$out/wide" --sha256 "$r6" --scale 150 --wide
python3 -B ../tests/bundle.py --extract-test "$out/trial"
(cd "$out/trial" && xvfb-run -a python3 -B -X utf8 -m unittest -v)
xvfb-run -a python3 -B -X utf8 ../tests/stage2.py
xvfb-run -a python3 -B -X utf8 ../tests/legacy_grants.py
python3 -B -X utf8 ../tests/faq_check.py
```

- [截图脚本](screens16.py) 独立解压、检查 CRC 和导入来源，创建私有合成库及四个绑定。禁止 Python 解析域名和建立连接。只截目标窗口并剥离元数据。切换、预览、展开、帮助返回、取消和关闭后比较草稿、已生成版本、绑定、副本、活动项和运行文件。额外核对内存中的工程、已保存内容、撤销栈、当前规则及筛选。脚本中的示例规则仅传给本地分析，核心只在准备阶段做语法检查。
- [结果窗回归](../client/test_result_ui.py) 覆盖下拉框跨两轮检查、Enter、翻页、Esc、帮助返回恢复滚动位置和选择、长短名称交替及清除旧结果。主界面另测 940×630 与 1120×752。配置比较和单目标比较分别覆盖未选组合、不可生成、未发布、旧副本、待重载和切换时失效。另测空表在左、在右、两边均为空以及非法端口，确认只保留本次能判断的一侧，详情保留两边的规则集名称。条件重复且动作与顺序同时变化时，两项都要标出。
- [核心回归](stage2.py) 单独使用真实 Xray 及回环接收端，11 组 36 个请求。Windows 作业从中文临时目录启动核对过的 74 成员 ZIP，保留官方 v2rayN 7.25.6 的 WPF、导入、绑定、独立写入、恢复、清理、活动项和路由回归。原生 Windows 旧版隔离升级扩展至 3、4、5、5.1。FAQ 浏览器检查可在安装 Playwright 和 Chromium 后加 `--browser`。
- 仅作业务路由预览。未验证用户的公网出口、DNS、TUN、实际传输或防漏。未接入 PPM，未改 VPS 或个人客户端，未进入第三阶段。

## 升级与回退

1. 关闭工作台，保留旧程序。在数据目录外私密备份整个 `%LOCALAPPDATA%\VPS-P3D2` 和同一时点的 v2rayN 自定义副本。勿上传备份或并开新旧版。
2. 在 PowerShell 执行 `Get-FileHash .\Workbench-r6.zip -Algorithm SHA256`，核对 `854939eda4aa41be4feecf8367e303621a3b299dcd4d7ebf2907b27e76f52818`。完整解压到新目录，用带 Tcl/Tk 的 Python 3.10+ 双击 `start.cmd`。确认标题为“修订 6 试用”。原项目无需重绑，离线核对无需保存、发布或重载。
3. 退回前先关闭新版并另存现状。用升级前的原程序、完整项目备份和对应副本在隔离环境恢复核对。若已写入外部副本，逐一核实同一时点的文件。切换程序不会撤销写入。来源无法对应时暂停恢复，避免覆盖或混用。[更多说明](../client/README.md)
