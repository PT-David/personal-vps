# VPS NetLab V0.1 · Windows 日常快测

当前版本 `0.1.0-beta.1`。Windows x64 的便携快测支持本地档案、历史筛选、离线报告和私人备份。 [下载独立 Windows ZIP](https://raw.githubusercontent.com/PT-David/personal-vps/netlab-v0.1.0-beta.1-windows/netlab/dist/VPS-NetLab-0.1.0-beta.1-windows-x64.zip) · [安装与回退](docs/Windows-README.txt)

## 升级与日常用法

1. 关闭旧程序，把 ZIP 中的程序文件覆盖到原目录，保留 `data/`、`reports/`、`logs/` 和 `backups/`。双击 `Start.cmd`，第一次打开旧库时自动创建迁移前备份。已有 Windows x64 Python 3.10+ 或 venv 可用。
2. **2 档案**可以选择、新建、修改、停用和启用。设备、接入网络、节点和套餐的可选字段放在高级设置。切换代理节点由用户完成。**Quick.cmd** 复用最后选中的启用档案。
3. **3 历史与报告**可按设备、线路、节点、协议、日期、状态和配置版本筛选。选择运行记录查看详情，输入 `o` 打开离线报告。
4. **4 备份与恢复**可创建私人 ZIP，并可恢复到独立新目录。用于回退时恢复 `pre-v2-*.zip` 到新目录，用 alpha.4 程序打开新目录。

数据和备份只在本地。SQLite 保存私有档案、配置快照、运行和逐请求样本。历史报告引用使用相对路径，可以移动整个便携目录。报告缺失时仍可查看 SQLite 记录。

## 测量与证据

HTTPS、TLS 校验、显式 SOCKS 和原生网卡采样沿用 alpha.4。报告按配置、设备、线路、节点、接入网络、协议、传输、TUN、目标、方向、方法、载荷和地址族对照，未知或不同时浏览原值。节点声明和核验状态分别展示。网卡报告默认显示有效接口，其他接口可展开。

诊断基线、健康判定和脱敏分享导出留待 Beta.2。本批 Windows x64 测试与真实线路验收分别记录。 [开发回报](results/V0.1.md) · [运行时与打包](docs/runtime.md)
