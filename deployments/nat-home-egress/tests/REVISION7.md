# 智能节点工作台 · 修订 7 试用验收

[#18](https://github.com/PT-David/personal-vps/issues/18) 第一批。直接沿用 [修订 6.1](https://github.com/PT-David/personal-vps/commit/af1d7d518a912ed9582930f3ce1bbdec81494b24)。提交、对应 Windows 作业和最终状态见本次增量 PR。仅供 Work 独立复验。

[Windows ZIP](../client/trials/Workbench-r7.zip) · 831597 字节 · 81 个文件

SHA-256 `74907a783c83c1885e3811c20db4c446462ca7c424a3e6df24b42ca51bfc73ad`

## 用两条现有线路试用

在同一套规则中把网站 A 设为家宽，B 设为莱卡云，C 设为「本机直连」。直连使用电脑自己的网络，会向目标暴露本机公网出口。它无需基础节点，也不保证和两个代理的 IP 都不同。无需购买第三条线路。

将已有组合复制为「TCP 备用」，保留同一套规则，点「全部改用 VLESS」。有多条候选时手选。确认后，两份 Custom 首次分别导入、绑定，前置 Socks 留空或 0。之后只需在 v2rayN 切换活动项，工作台可以关闭。只观察新连接。旧的双出口项目无需预建其他出口。

## 从 ZIP 启动的界面

以下为 Linux 私有 Xvfb 中的真实 Tk 窗口，使用合成数据。组合操作测试覆盖 940×630 和 1120×752 两种主窗尺寸。Windows 的交互记录另见 CI。

| 在节点库添加出口，已有引用时禁止移除 | 日常组合逐行选线路 |
|---|---|
| ![管理出口](examples/r7/exits.png) | ![四出口日常组合](examples/r7/daily.png) |
| **B 仍命中同一出口，协议与跳跃不同** | **缺失日本线路，点编辑补齐** |
| ![比较同一网站](examples/r7/switch.png) | ![定位缺失线路](examples/r7/missing.png) |

## 复验矩阵

| 目标 | 日常 | TCP 备用 |
|---|---|---|
| full:a.example.org | 台湾家宽 · 固定 HY2 | 台湾家宽 · VLESS |
| full:b.example.org | 莱卡云 · 跳跃 HY2 | 莱卡云 · VLESS |
| full:c.example.org | 日本 · VLESS | 日本 · VLESS |
| full:d.example.org | 美国 · 固定 HY2 | 美国 · VLESS |
| other.example.org、sub.a.example.org | 默认莱卡云 · 跳跃 HY2 | 默认莱卡云 · VLESS |

- **配置与预览**　[组合编辑](../client/test_combo18.py)、[离线比较](../client/test_preview18.py) 和 [作用范围](../client/test_multi18.py) 检查稳定 ID、同名异 ID 映射、旧 proxy → LC、直连、阻断与保留名冲突。改名不改引用。缺少线路允许保留草稿，阻止所属规则集发布。预览和取消不写入副本。多出口不继承旧对照，显示未核验。
- **实际加载**　[Windows 工作流](../../../.github/workflows/p3d-windows.yml) 使用固定摘要的官方 v2rayN 7.25.6 和 Xray 26.10.10（701af60）。[multi18.py](multi18.py) 在隔离 WPF 中导入两份 Custom，核对活动 ID、监听、运行文件及协议。依次选日常、备用、日常。改默认到日本，未命中的两项随之变化，再引入第五出口替换一项。每轮打开新连接。Linux 对此步骤模拟导入，不计为原生加载。
- **隔离接收端**　另起真实 Xray，保留路由并把测试出站导向可区分的本机接收端。50 次请求覆盖上述七轮、后缀与精确规则先后顺序、两代理加直连、无 LC 和拒绝场景。日本拒绝时 C 连接失败，默认、后续规则和直连接收端均未收到该请求。显式指定代理没有自动换线。
- **传输边界**　另验 4 次本地发起连接的 TLS / QUIC 首包。未进行完整上游协议握手、生产线路连接或公网 IP 确认。接收端命中和客户端加载各自单独记录。逐出口联网核验留待 #19。
- **DNS**　保留已有 DNS 模板、显式规则和保护规则。dns-module 兜底优先使用已选 LC，其次是代理默认出口，再取稳定编号排序中的首个实际使用的代理，均无时阻断该兜底。保留已有本机解析及显式 DNS 直连路径，不按地区拆分 DNS。
- **升级与写入**　[upgrade18.py](upgrade18.py) 从校验过的 6.1 ZIP 创建三份已绑定副本、A/B 草稿和历史。首次读取不写入。只更新 A 时 B 的副本、草稿、活动选择和绑定保持，旧包能重开整套还原备份。另测只写 A 一份后重开补写、第二份失败恢复、旧预览拒绝、无变化保存、独立 B 继续发布、解绑和历史恢复。

## 可复现步骤

从 `deployments/nat-home-egress/client` 执行，使用隔离测试机、带 Tk 的 Python 3.10+、Xvfb、xauth、中文字体、ImageMagick 和上述版本的已校验 Xray。环境变量 `P3_CORE` 指向该核心的绝对路径。浏览器检查另需 Playwright 和 Chromium。

```sh
out=$(mktemp -d)
python3 -B ../tests/bundle.py --extract-test "$out/trial"
(cd "$out/trial" && xvfb-run -a -s '-screen 0 1600x1000x24' python3 -B -X utf8 -m unittest -v)
xvfb-run -a -s '-screen 0 1600x1000x24 -nolisten tcp' python3 -I -B -X utf8 ../tests/screens18.py trials/Workbench-r7.zip "$out/screens" --sha256 74907a783c83c1885e3811c20db4c446462ca7c424a3e6df24b42ca51bfc73ad
xvfb-run -a python3 -B -X utf8 ../tests/multi18.py
xvfb-run -a python3 -B -X utf8 ../tests/upgrade18.py
python3 -B ../tests/faq_check.py --browser
```

本地解包回归共 226 项，224 项通过，仅跳过 Windows 目录联接和 Win32 权限两项。另有 12 次焦点回归通过。原生 Windows 结果以 PR 链接中对应提交的作业日志为准。

## 升级与回退

1. 关闭旧工作台，保留原程序。私密备份整个 `%LOCALAPPDATA%\VPS-P3D2` 和相应 v2rayN 自定义文件、配置。备份放在当前数据目录外。
2. 运行 `Get-FileHash .\Workbench-r7.zip -Algorithm SHA256` 并核对摘要。完整解压到新目录，双击 `start.cmd`。先核对旧组合、草稿和绑定，再保存。不要同时启动新旧工作台。
3. 回退时关闭工作台和客户端，另存当前状态，配套还原升级前的数据目录、客户端配置与副本，再运行 6.1，核对活动项并手动重载。只换程序不会撤销已更新的文件。不要用旧程序编辑含新增出口的新数据。

详见[使用说明](../client/README.md)和[软件内 FAQ](../client/faq.html)。本批没有改动 PPM、日用客户端、VPS 或系统网络。
