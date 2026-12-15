# P3D 2.0 接口

面向本机用户进程。标准库 Python 3.10+、Windows x64、v2rayN 7.25.6 默认目录布局和 Xray 26.10.10 / 701af60。避免在工具箱中重复实现规则处理。样例文件是局部规则，不包含部署材料。

## Python 调用

以下模块位于解压目录。路径参数使用 pathlib.Path。入口为同步函数。除 Verifier.check 外，失败会抛出异常，调用方用 sync.reason(exc) 获取脱敏原因，禁止记录异常原文、调用参数、对象或进程输出。

| 函数 | 返回与影响 |
| --- | --- |
| sources.discover()、sources.catalog(root) | 候选安装目录、活动规则集、可选规则集和按类型筛选的节点备注。只读，结果仅在本机展示 |
| sources.setup(root, rule_name, names, code, agreed) | 校对主本和六个角色。names 以 modes.ROLES 为键、唯一备注为值，agreed 必须显式为 True。用 sync.atomic(folder / "settings.json", prefs) 在工具自己的私有目录保存返回值 |
| sources.additions(prefs, targets=True) | 仅生成缺少的引用及可选测试规则，供用户手动追加。未写 GUI |
| sources.selection(root, rule_name, names, clipboard=None) | 只读查询有序规则、六个原生记录、主本信息。clipboard 可为全选导出且已解码的规则数组 |
| sources.snapshot(prefs) | 校验活动主本 ID、六个节点 ID、原生普通固定 HY2、TUN 和域名策略，返回 base、rows、profiles、defaults。包含机密 |
| modes.generate(base, rows, profiles, code, defaults) | 校验动态标签、六个独立有效出站、身份和私有校验码。返回三份完整 Xray 对象，仅在内存中处理 |
| sync.run(action, folder=sync.DEFAULT, clipboard=None) | preview 预览、sync 原子发布、rollback 校验并切回上版、check 比对当前运行文件。返回可序列化的脱敏字典 |
| sync.release(folder) | 返回经摘要和核心验证的本地发布目录和清单。不要向外发送目录内容 |
| verify_windows.Verifier(folder).check() | 同一实例先测原生，再依次测用户选中的组合。返回下述字典，失败返回 error。仅在用户点击时发起两次 HTTPS 请求 |

本地部署校验码是独立核实过的服务端资料经 modes.binding 规范化后生成的 SHA-256、无填充 Base64URL 摘要，绑定两组固定与跳跃 HY2 身份、主入口、SNI、证书、端口集合及对应 VLESS 身份和 REALITY 参数。它用于防止选错源，不提供登录能力，不是数字签名。仅从私有交付通道取得，不用待检查的节点自签自验。变更信任材料后须基于新服务端证据重新签发校验码。拥塞、间隔及备注未写入该码。改名须在 GUI 调整规则并重新确认映射。

## CLI 与输出

在解压目录运行 `py -3 -B sync.py preview`。可把 preview 换成 sync、check、rollback。preview 和 sync 可用 `--clipboard` 交叉核对已保存的规则与 v2rayN 全选导出。默认使用向导设置，`--folder` 可指定独立数据目录。标准输出一条 JSON，包含 action、status、规则摘要及适用的结果。语法检查和运行文件比对不会访问测试网站。

`py -3 -B verify_windows.py` 输出原生基准后等待用户切换，每按一次回车验证当前模式，最多三次。标准输出逐行 JSON，标准错误只给操作提示。每次读取实际选择的模式，重复选择不会验证其他模式。半小时内复用同一实例，地址对照只存内存。CLI 正常结束或用户输入 q 退出为 0，拒绝或检查失败为 1，参数错误为 2。判断验收需检查三个不同模式的 JSON，不依赖退出码。

```json
{
  "schema": 1, "mode": "HY2-hop", "rules": "example_only",
  "status": "pass", "reason": null, "protocol_evidence": "config_only",
  "port_hopping": "not_tested",
  "results": [
    {"target":"ipv4.icanhazip.com","expected":"LC","observed":"LC","status":"pass","reason":null},
    {"target":"api.ipify.org","expected":"HOME","observed":"HOME","status":"pass","reason":null}
  ]
}
```

上面仅为结构示例。mode 取 native、HY2、VLESS、HY2-hop，无法确认时为 null。rules 是规范化规则 SHA-256 的前 12 位，未加载时可为空。总状态 reference 表示建立对照，pass 表示这一次运行文件与两个 IPv4 类别符合，error 表示失败。目标还可能为 not_tested 或 mismatch，observed 无法识别时为 unknown。不写日志、不记录真实地址、凭证、订阅或配置。进程和文件比对不能独立证明核心已接受每一条规则。

## 复现

在已解压目录运行 `start.cmd --smoke` 测 Tk 初始化与中文控件，窗口自动退出。再运行 `py -3 -B -X utf8 -m unittest -v` 测合成数据库、规则、发布、回退和模拟网络结果。设置环境变量 P3_CORE 为指定版本 Xray 可执行文件的绝对路径可额外测试真实语法。无显示环境会跳过 GUI 测试。所有测试都不需要真实配置或外网。
