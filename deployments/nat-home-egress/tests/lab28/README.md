# #28 · Windows 隔离验收包

**这是独立复验套件。工作台应用仍是原样的 8.4。** 如只想查看结果，请打开同一 PR 的 `deployments/nat-home-egress/reports/r8.4-lab/README.md`。没有验收通过真实网卡接管、权限恢复或全机防漏。PPM 经用户确认暂缓。请继续使用普通版。

| 包内路径 | 用途 |
|---|---|
| `client/trials/Workbench-r8.4.zip` | [#27 的试用原件](https://raw.githubusercontent.com/PT-David/personal-vps/663c769b176973111b94b9990955cd9fe004965c/deployments/nat-home-egress/client/trials/Workbench-r8.4.zip)，SHA-256 `4f0a46930eae55e7961be8f87b0bb36f0c39f257ec5ff192038b320524438986`。日常仍用普通版。不要直接覆盖旧目录 |
| `tests/lab28/audit28.py`、`checks28.py` | 离线检查脱敏证据和异常反例，无需启动客户端或核心 |
| `tests/lab28/capture28.py` | 用 Tk 打开 Windows 的已记录结果。独立查看器，不改工作台 |
| `tests/lab28/run28.py` | 带独立超时看护的入口。Windows 限全新 GitHub 托管机，Linux 仅作补充。不要拆开执行子进程 |
| `tests/lab28/bundle28.py` 与 `SHA256SUMS` | 打包白名单、内层试用包和每份文件的校验记录 |

## 建议先离线复查

使用 Python 3.12。在包根目录运行，最后一个参数换成 PR 里的 `windows` 证据目录。若要检查 Linux 结果，改成 `linux` 目录，仅执行第一行。无需账号、密钥或真实配置。

```powershell
python -I -B -X utf8 tests/lab28/checks28.py <证据目录>
python -I -B -X utf8 tests/lab28/capture28.py <Windows证据目录>
```

- `ordinary.json` 来自隔离 WPF 的普通 Custom。启用的是普通 VLESS 和普通固定 HY2。没有在 WPF 中选择 TUN 版。只用接收端取证的行不推断命中了哪条具体规则。v2rayN 启动后的自动可用性检查另用专属回环端口，单独累计连接数。该端口故意不返回 HTTP 成功，不触发后续公网 IP 查询。
- `receipts.json` 记录独立 Xray 实验。`SOCKS-ordinary` 是普通 mixed，`SOCKS-mixed-tag-tun` 将设备换为同标签的本机 mixed，**仍显式指定 SOCKS**。`no-proxy` 直接使用数值地址套接字，独立接收端可区分直连。`>>` 为默认，`->` 为规则命中。`none` 表示观察窗口内无回执，需结合核心决策、客户端结果和正对照判断。
- 成功应用请求由接收端核对编号并原样返回。拒绝的 TLS 握手尚未发送应用编号，该编号只用来关联串行实验、核心记录和零收包检查。DNS 使用事务号，UDP 比对负载。QUIC 同时回放受控 Initial，并通过 qh3 完成独立的 HTTP/3 GET。临时 CA 仅加入测试客户端，校验证书主机名、双侧 h3 协商、HTTP 200 和原编号回显。未运行真实浏览器。跳跃按同次运行中两端端口变化和原 TLS 流上的后续响应判定。
- `controls.json` 只留系统版本、权限标志、状态计数、阶段和同一性结果。对比项包括适配器、接口、地址、活动路由、DNS、代理、系统防火墙配置与服务。未枚举所有 WFP 过滤器，不能排除采样间隙的瞬时变化。另有 9 组纯合成前缀判断，涵盖单栈、双栈、分段完整、局部与未知情况，不改实际路由。
- 所有登录材料、TLS 证书、链路配置、数据库、原始日志和系统状态指纹均不作为证据发布。实验身份仅在运行时生成。测试使用专用合成数据和数值回环地址，不访问 IP 查询站。

## 复跑安全子集

**Windows**　复用仓库 `.github/workflows/workbench-lab.yml` 的 Windows Server 2022 托管任务及其校验命令。另由 pip 下载按 SHA-256 固定的 qh3 2.1.2 测试轮包。仅解包至用完即清理的临时目录。沿用 Git for Windows 的 OpenSSL，不向系统安装证书。以提交中的白名单核对 ZIP 后解到全新 `RUNNER_TEMP` 子目录。工作流核验 v2rayN 7.25.6 官方 x64 包、GUI、配套 Xray 26.10.10 和伴随核心。脚本仅管理自己创建的测试进程，不请求提升权限，不操作网络设置。不要在自托管机或日用 Windows 伪造这些环境变量。遇到基线不明、出现目标网卡、核心残留或系统字段漂移时立即停测，不继续请求。

**Linux 补充**　仅在专用临时目录、Python 3.12（含 Tk）、OpenSSL 3、已核验的官方 Linux x64 Xray 26.10.10 上使用。核心 SHA-256 必须是 `4cca4de3ab8c16b3803a70e9ebe0570d2a72480c716d89aa91603ec568bf0f44`。将 `P3_CORE` 指到该二进制后执行下列命令。此路径没有 WPF、网卡与 Windows 系统状态证据。

```sh
export LAB28_WHEELS="$(pwd)/lab-wheels"
python3 -I -B -m pip --disable-pip-version-check download --no-cache-dir --no-deps --only-binary :all: --require-hashes -r tests/lab28/qh3-pins.txt -d "$LAB28_WHEELS"
python3 -I -B -X utf8 tests/lab28/run28.py new-linux-receipts
python3 -I -B -X utf8 tests/lab28/checks28.py new-linux-receipts
```

## 若未来具备专用可恢复 Windows

1. 只使用明确授权、有独立控制台、可恢复快照和外部看护的隔离环境。先留普通版本项目、完整客户端与网络基线。网卡外侧另设受控的直接监测、DNS 和互相独立的协议接收端。回环地址通常绕开设备，不可当作网卡外侧目标。
2. 查验普通三个 Custom 与绑定，使用普通 SOCKS 建立编号对照。按 8.4 内 `TUN.md` 只生成一份关联版。先单独核验管理员拒绝路径。未获授权、状态不明或存在其他接管设备就退出。
3. 只能由 v2rayN 管理一个 TUN。核对实际运行文件、监听、唯一设备、双栈路由、DNS、代理和系统防护。另用无系统代理、无 SOCKS 的应用直接访问实验地址。同 IP 不同可见 TLS 名应到各自接收端，阻断目标没有回执，直连监测无意外记录。旧连接单列，切换后另建新连接。未覆盖的地址族、程序或协议保持未测。
4. 一次只测一个退出或故障场景。先停请求，再选原普通版重载，关闭 TUN，复查系统基线和三份绑定。错误出口、意外直连、设备冲突、残留、超时或控制台不可用均停止。无法确认恢复就从独立控制台回滚隔离快照。不得删除无关路由、关闭防护或让另一个核心接管来凑结果。

升级请保留工作台目录、v2rayN 程序、数据和 Custom 同一时点的完整本机备份。试用包解到新目录。使用新关联字段后，回旧程序前先返回普通版，退出两个程序并整套恢复。单独使用离线核对脚本不需要升级或回退。
