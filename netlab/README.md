# VPS NetLab V0.1 · Windows 日常快测

当前版本 `0.1.0-beta.2`。使用配有 Python 3.10+ 的 Windows x64 电脑运行便携式快测。 [下载 Windows ZIP](https://raw.githubusercontent.com/PT-David/personal-vps/netlab-v0.1.0-beta.2-windows/netlab/dist/VPS-NetLab-0.1.0-beta.2-windows-x64.zip) · [安装、字段、恢复与回退](docs/Windows-README.txt)

## 日常使用

- 关闭旧版，覆盖程序文件，保留 `data/`、`reports/`、`logs/` 和 `backups/`。双击 **Start.cmd** 进入主菜单，或用 **Quick.cmd** 测最近明确选中的启用档案。
- 主菜单按快测、切换线路、管理档案、历史与报告、工具与设置分区。完成后留在该次结果页，可开本次报告、再测、查历史或返回主菜单。选择切换时先确认代理客户端的实际线路。
- 快捷建档只填线路名、协议和 SOCKS 端口。编辑时按基本线路、VPS、客户端接入、节点或套餐分组，保存前预览。回车保留，选填项用 `-` 清空，`:q` 返回。
- Windows 控制台和支持 VT 的终端使用颜色辅助阅读，`NO_COLOR` 或 `Start.cmd --plain` 可关闭颜色。脚本可用 `Quick.cmd --once`，输入重定向时默认一次退出。

## 诊断与数据

报告分别显示应用吞吐、TTFB、套餐参考比、历史保持率、网卡窗口、ICMP RTT 和调用耗时。已核验且至少有五个同条件有效历史样本时，才参考配置阈值。路径未核验的记录可查看声明路径参考。缺重要条件时保留原值。历史详情可以审阅纳入依据、标记异常并重新计算。

本次结果和历史详情均可生成脱敏分享 ZIP。它只保存选定数字和结构化证据。工具与设置中的私人备份用于保全数据库和报告，恢复到独立目录。旧报告和现有 schema 3 数据可继续使用。 [运行时与数据结构](docs/runtime.md) · [开发回报](results/V0.1.md)
