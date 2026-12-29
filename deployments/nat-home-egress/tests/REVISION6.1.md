# 智能节点工作台 · 修订 6.1 试用复核

[下载 Windows ZIP](../client/trials/Workbench-r6.1.zip)　·　[修订 6 原始记录](REVISION6.md)　·　[PR #17 复审要求](https://github.com/PT-David/personal-vps/pull/17#issuecomment-8176264097)　·　[PR #15 补充反例](https://github.com/PT-David/personal-vps/pull/15#issuecomment-8176261171)

**本次复核范围为第二阶段。** 从修订 6 的 `bb7418254fded8b2ec265baca8050e2be03a6d85` 继续，保留修订 5.1 基线与两张预览窗口的布局。ZIP 共 76 个文件，806772 字节。SHA-256 为 `4e94bbfd45033f6f95017eb6f7efe9b36eb7bad974deaf223a64938054687686`。Windows 作业、最终提交和独立复核交接见 [PR #17](https://github.com/PT-David/personal-vps/pull/17)。

## 小窗口里的三行组合

同一套合成样本有两个同名的 44 字规则集、三个 46 字组合和两侧 52 字节点别名。规则页编辑 A，首页选中 B，模拟活动副本和监听归属匹配 B。点击「检查 v2rayN 当前节点」后仍选中 B，没有改动 A。各轮临时库独立生成 ID 和时间。

| 窗口与 Tk 缩放 | 核对前 | 核对后 | 表格高度 | 完整可见行 |
|---|---|---|---|---|
| 修订 6，940×630，100% | [首页](examples/r61/before/home-before-100.png) | [复现消失](examples/r61/before/home-after-100.png) | 70 → 26 px | 核对后 0 |
| 6.1，940×630，100% | [首页](examples/r61/after/home-before-100.png) | [已匹配](examples/r61/after/home-after-100.png) | 212 → 212 px | 3 |
| 6.1，1120×752，125% | [首页](examples/r61/after/home-before-125.png) | [已匹配](examples/r61/after/home-after-125.png) | 334 → 334 px | 3 |
| 6.1，1120×752，150% | [首页](examples/r61/after/home-before-150.png) | [已匹配](examples/r61/after/home-after-150.png) | 334 → 334 px | 3 |

![修订 6.1 首页完成核对](examples/r61/after/home-after-100.png)

- [可见性回归](../client/test_layout.py) 逐条检查行边界、行底识别和滚动范围。另测 940×630 的 150% 缩放和 18 行列表的 Home、End、上下键。选中组合后按 Enter 或点击「组合详情」可核对原名、两侧线路和完整建议。
- 重名规则集在选择前就显示短编号。[100% 下拉](examples/r61/after/sets-100.png) · [125%](examples/r61/after/sets-125.png) · [150%](examples/r61/after/sets-150.png)。[命名测试](../client/test_workbench.py) 覆盖短标识碰撞、合法 48 字规则集、VLESS 与跳跃 HY2 混合、多次新建和原有标点。只缩短自动拟名，预留重名编号，已有名称与引用不改。
- 首页、规则页、节点库和设置页按用途分组操作。主动作保留强调色，删除单列。诊断首屏先显示结论，[检查详情](examples/r61/after/diagnostics.png) 按组合汇总通过项，异常单列。
- 删除组合后，当前组合列表和默认清理选择器不再列出它。[清理预览](examples/r61/after/archive.png) 只有存在可追溯历史归属时才显示 [历史存档](examples/r61/after/history.png)。查询只限定清理范围，不会恢复组合。共享历史、回退所需版本、仍有授权或恢复引用的资料受保护，外部导入副本保留。[筛选和清理测试](../client/test_archive_list.py)

## 比较与帮助

| 重放输入 | 无目标 | 输入 example.org，TCP 443 |
|---|---|---|
| A 首条路由及 DNS 到家宽，第二条仅路由到莱卡云。B 仅后一条 | [首条动作和 DNS 范围](examples/r61/after/scope-config.png) | [左家宽，右莱卡云](examples/r61/after/scope-target.png) |
| 相同域名，两种网络顺序 tcp,udp 与 udp,tcp | [首条动作](examples/r61/after/network-config.png) | [顺序不产生虚假条件差异](examples/r61/after/network-target.png) |

[配置及目标往返测试](../client/test_compare.py) 对齐编译后的业务条件，单列 DNS 范围，清空目标后不沿用旧结论。保留跨入站条件联合覆盖时的保守候选提示。这里只比较配置，未请求目标站点。

[帮助返回测试](../client/test_result_ui.py) 在展开的比较页滚动，记录输入、选择和滚动区间。打开 FAQ 检查搜索框焦点，Esc 后检查原画布焦点、原输入和完整滚动区间，再按 Page Down 验证实际翻页。独立 1600×1000 Xvfb，指针分别置于 (500,300) 和 (1450,900)，100% / 125% / 150% 各一次。无窗口管理器 6/6，xfwm4 6/6。

**窗口清理回归**　[首轮 Windows 作业](https://github.com/PT-David/personal-vps/actions/runs/52520539680/job/162488583019) 在比较用例起始处报 `Tcl_AsyncDelete`。在独立进程延后自动回收，复跑 20 个存档测试，初包留有 8 个已关闭的 Tk 根对象。改为销毁窗口后在界面线程回收，并在新用例启动 Xray 子进程前再次回收。[复现检查](tk_cleanup.py) 要求全部根对象在主线程回收。此补丁只改试验夹具，未调整业务逻辑或减少断言。

**帮助焦点的反向测试**　[第二轮 Windows 作业](https://github.com/PT-David/personal-vps/actions/runs/52521643960/job/162492293635) 已跑完 209 项，三档缩放的 Esc 返回与实际翻页全部通过。唯一失败在销毁帮助前，测试让被模态窗口拦住的输入框取得焦点，Windows 此时仍把输入留给帮助搜索框。用例改成先验证模态状态，释放抓取并收起帮助，确认焦点已移到另一字段后再执行延迟销毁。保留销毁前后原有焦点断言和未调用旧字段 focus_set 的断言。常规 Esc 路径仍在帮助可见、持有抓取的状态下验证。

**证据边界**　截图来自 Linux 在独立 Xvfb 中实际运行的 ZIP，使用合成项目、模拟客户端和 Tk 缩放，字体沿用像素大小。原生 Windows 运行同一包的测试，并使用隔离 WPF 与 Xray。实体多屏 DPI、输入法、用户桌面及公网出口不在这组证据内。未改 VPS、PPM 或真实客户端。

## 复跑

从本提交的 `deployments/nat-home-egress/client` 执行。Linux 需 Python 3.10+ 与 Tk、Xvfb、xauth、ImageMagick 的 import、Noto Sans CJK SC、xfwm4、dbus-run-session 和 xprop。先把 P3_CORE 设为已核验的 Xray 26.10.10（701af60）绝对路径。仅在隔离环境使用合成数据。

```bash
set -eu
out=$(mktemp -d)
tests=$(cd ../tests && pwd)
python3 -B ../tests/bundle.py --extract-test "$out/trial"
python3 -I -B -X utf8 ../tests/screens61.py trials/Workbench-r6.zip "$out/before" --baseline
python3 -I -B -X utf8 ../tests/screens61.py trials/Workbench-r6.1.zip "$out/after" --sha256 4e94bbfd45033f6f95017eb6f7efe9b36eb7bad974deaf223a64938054687686
(cd "$out/trial" && xvfb-run -a python3 -I -B -X utf8 "$tests/tk_cleanup.py")
(cd "$out/trial" && bash "$tests/focus61.sh")
(cd "$out/trial" && xvfb-run -a -s '-screen 0 1600x1000x24' python3 -B -X utf8 -m unittest -v)
xvfb-run -a python3 -B -X utf8 ../tests/stage2.py
xvfb-run -a python3 -B -X utf8 ../tests/legacy_grants.py
python3 -B -X utf8 ../tests/faq_check.py
```

[截图脚本](screens61.py) 核验包哈希、CRC、导入位置及检查前后的文件快照。为旧包单独加载同一个外部样本，界面由旧包自身提供。[核心测试](stage2.py) 核对 11 组共 36 个回环请求。原生回归见 [Windows 工作流](../../../.github/workflows/p3d-windows.yml)。安装 Playwright 和 Chromium 后可给 FAQ 检查追加 `--browser`。

## 升级和回退

1. 关掉工作台，保留旧程序。私密备份整个 `%LOCALAPPDATA%\VPS-P3D2` 和同一时点的 v2rayN 自定义副本。备份放在程序和数据目录之外。
2. 用 `Get-FileHash .\Workbench-r6.1.zip -Algorithm SHA256` 核对上方哈希，完整解压到新目录。使用带 Tcl/Tk 的 Python 3.10+，双击 `start.cmd`。确认标题为「修订 6.1 试用」，先核对组合、规则、草稿和绑定。无需为试用重新绑定或保存更新。
3. 回退前先关闭新版，另存现状。用旧程序与升级前成套备份在隔离目录核对。若曾写入外部副本，逐一核对同一时点的对应文件，切换程序不会撤销写入。来源不明时不要混用或覆盖。[完整说明](../client/README.md)
