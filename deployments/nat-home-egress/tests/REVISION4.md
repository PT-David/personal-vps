# 修订 4 试用核对单（#12）

从 #11 的 `20337bee80c8925e8b0e3e6cf51412b945bfeba5` 继续，包含 #10。保留完整 Custom、手动切换和手动重启服务。没有新增后台驻留或变更旧协议。本次提交对应的下载、校验和、Windows 运行和结果见 PR。旧的 P3D4-Windows.zip 不代表本次试用。

## 升级与回退

1. 关闭工作台，私下备份整个 `%LOCALAPPDATA%\VPS-P3D2` 和 v2rayN 自定义副本到数据目录以外。保留修订 3 程序和对应备份，避免同步和并行运行。
2. 用 PowerShell 的 `Get-FileHash .\Workbench-r4.zip -Algorithm SHA256` 比对 PR 数值，完整解压到新目录，用带 Tk 的 Python 3.10+ 运行 `start.cmd`。先核对组合、草稿和绑定。已有旧绑定直接在设置中查看，不必重复回退。
3. 整版回退只移动本地版本指针。外部副本、授权和活动项仍保留。回到新版可以继续管理原组合。确需撤销某一项时，逐项核对完整编号、来源版本、记录和文件尾号。解绑后重新写入需要重新授权。
4. 回到修订 3 程序前关闭工作台，另存当前状态。仅在隔离目录把升级前完整备份还原到空目录，配套使用同一时点的外部副本和旧程序，先只读核实。保留新版目录。来源无法对应时暂停写入。详见[使用指南](../client/README.md)。

## 复核入口

| 项目 | 操作与证据 |
| --- | --- |
| 旧包与原生 Windows | 隔离流水线核验 v2rayN 7.25.6 官方包和试用包逐项内容，在中文路径运行启动器。用 `removal.py`、`legacy_grants.py` 核对 WPF 导入、手动切换、Xray 进程、回退后恢复、再发布 A、打开修订 3 已异常项目及逐条解除。三个保留绑定和副本逐字节比对。 |
| 保护与清理 | `test_grants`、`test_archive_list`、`test_archive_scope`、`test_history` 覆盖取消、重复、同名同内容、修改、丢失、授权变化、33 个同名历史项、筛选失效、正常发布、自动清理、混合保护和中断续清。 |
| 顺序与加载 | `test_positions` 覆盖过滤后在完整六条中插第四、首尾、锚点、移动、取消、撤销、重开和局部发布。`test_activity` 用合成快照和模拟监听区分三项已绑定与一项未绑定、选中未重载、进程未知和只改工作台选择。 |
| 界面 | `test_layout` 设置 940×630 和 Tk 100%、125%、150% 等效缩放，含长中文。`test_home` 让原生下拉跨两个自动检查周期。`test_widgets`、`test_faq` 核查焦点与悬停、Esc、嵌套返回、草稿和选区。软件内问答和离线 HTML 同源，由 `faq_check.py` 检查索引和 21 幅图。 |

复现可在隔离客户端目录设置 `P3_CORE` 指向受核验的 Xray 26.10.10，执行 `python -B -X utf8 -m unittest -v`。源目录运行 `python -B ../tests/bundle.py` 核对 ZIP 清单、CRC、字节与摘要。原生 WPF 脚本仅用于一次性 CI。Linux 回放中的 WPF 数据和监听状态为模拟，不能代替 Windows 证据。Tk 模拟不覆盖物理显示器混合 DPI、个人输入法和实际日用配置。未测试用户线路或公网出口。

## 合成界面示例

用 `examples_r4.py` 在一次性 Xvfb 桌面生成。使用测试别名、临时编号和模拟活动记录，不含真实客户端数据。以下是示例，Windows 运行结果另列在 PR。

![工作台选择与 v2rayN 选择分开](examples/r4-home.png)
![仅查看已移除组合，旧授权仍保护历史](examples/r4-history.png)
![从完整规则集指定序号](examples/r4-insert.png)
![确认真实的前后位置](examples/r4-preview.png)
![用旧名检索内置问答](examples/r4-help.png)
