"""7.25.6 AppManager.GetCoreType for HY2. Only closed, non-identifying states leave this module."""

from dataclasses import dataclass

from common import Refused

# ECoreType. An unrecognized number is not evidence of a usable core.
CORES = {
    1: "v2fly",
    2: "Xray",
    4: "v2fly v5",
    13: "mihomo",
    21: "Hysteria",
    22: "NaiveProxy",
    23: "TUIC",
    24: "sing-box",
    25: "Juicity",
    26: "Hysteria2",
    27: "Brook",
    28: "OverTLS",
    29: "ShadowQUIC",
    30: "Mieru",
    99: "v2rayN",
}
UNKNOWN = "待确认"
NODE = "节点指定"
INHERITED = "继承 HY2 设置"
DEFAULT = "7.25.6 默认"
CHECK_DATA = "请核对 v2rayN 版本与数据目录，确认选中同一套 7.25.6 的数据。"
CHECK_OPTIONS = "请在 v2rayN 的「设置 → Core 类型设置」核对 Hysteria2，保存后重新读取。"


@dataclass(frozen=True)
class Decision:
    core: str
    basis: str
    fields: dict
    problem: str = ""
    action: str = ""

    def safe(self):
        return dict(core=self.core, basis=self.basis, fields=self.fields)

    def details(self, keys=None):
        return "　".join(k + " " + self.fields[k] for k in keys or self.fields)

    def check(self):
        if self.problem:
            raise Blocked(self)


class Blocked(Refused):
    def __init__(self, result, prefix="", receipt=""):
        self.result = result
        self.title = prefix + result.problem
        self.receipt = receipt
        super().__init__(" ".join((self.title, result.action, "详情", result.details(), receipt)).rstrip())


def _get(obj, name, default):
    # System.Text.Json is case-insensitive. Refuse duplicates even when their values agree.
    if not isinstance(obj, dict):
        raise ValueError
    matches = [value for key, value in obj.items() if key.lower() == name.lower()]
    if len(matches) > 1:
        raise ValueError
    return matches[0] if matches else default


def _protocol(app):
    choices = _get(app, "CoreTypeItem", None)
    if choices is None:
        return None
    if not isinstance(choices, list):
        raise ValueError
    match = None
    for item in choices:
        kind = _get(item, "ConfigType", None)
        core = _get(item, "CoreType", None)
        if type(kind) is not int or kind <= 0 or type(core) is not int or not 0 < core <= 2147483647:
            raise ValueError
        if kind == 7:
            if match is not None:
                raise ValueError
            match = core
    return match


def _mode(extra, label):
    try:
        value = _get(extra, label, None)
    except ValueError:
        return "重复"
    if value in (None, ""):
        return "空"
    return "有文本" if isinstance(value, str) else "类型异常"


def assess(row, app, extra):
    """SQLite NULL inherits. A missing column provides no such evidence."""
    version = row.get("ConfigVersion")
    choice = row.get("CoreType")
    fields = {
        "ConfigVersion": "匹配" if type(version) is int and version == 4 else "不符",
        "CoreType": "留空" if choice is None else "已指定",
        "CoreTypeItem": "未使用",
        "GrpcMode": _mode(extra, "GrpcMode"),
        "XhttpMode": _mode(extra, "XhttpMode"),
    }
    for key in ("ConfigVersion", "CoreType"):
        if key not in row:
            fields[key] = "缺列"
    if "缺列" in fields.values():
        return Decision(UNKNOWN, UNKNOWN, fields, "无法判断 HY2 核心，节点库缺少必要列", CHECK_DATA)
    if fields["ConfigVersion"] != "匹配":
        return Decision(UNKNOWN, UNKNOWN, fields, "无法判断 HY2 核心，节点结构版本不符", CHECK_DATA)
    basis = NODE
    if choice is None:
        try:
            choice = _protocol(app)
        except ValueError:
            fields["CoreTypeItem"] = "格式异常或重复"
            return Decision(
                UNKNOWN, UNKNOWN, fields, "无法判断 HY2 核心，协议设置不完整或重复", CHECK_OPTIONS
            )
        if choice is None:
            choice, basis = 2, DEFAULT
            fields["CoreTypeItem"] = "无 HY2 项"
        else:
            basis = INHERITED
            fields["CoreTypeItem"] = "唯一 HY2 项"
    if type(choice) is not int or choice not in CORES:
        fields["CoreType" if basis == NODE else "CoreTypeItem"] = "无法识别"
        action = "请在 v2rayN 核对该节点指定的核心和程序版本。" if basis == NODE else CHECK_OPTIONS
        return Decision(UNKNOWN, basis, fields, "无法识别 HY2 核心，" + basis, action)
    core = CORES[choice]
    if core != "Xray":
        origin = "节点指定" if basis == NODE else "继承了 HY2 的协议设置，使用"
        return Decision(
            core,
            basis,
            fields,
            f"这条 HY2 {origin} {core}",
            "请另选使用 Xray 的 HY2 节点。无需更改全局核心。",
        )
    return Decision(core, basis, fields)


def remove_editor_defaults(proto, transport):
    """Only the complete 7.25.6 AddServerViewModel signature on a checked Xray HY2.

    Work on decoded copies. Never normalize arbitrary options from other protocols.
    """
    if (
        proto.get("vmesssecurity") == "auto"
        and proto.get("vlessencryption") == "none"
        and type(proto.get("wgmtu")) is int
        and proto["wgmtu"] == 1280
        and transport.get("KcpHeaderType") == transport.get("RawHeaderType") == "none"
        and transport.get("GrpcMode") in ("gun", "multi")
        and transport.get("XhttpMode") == "auto"
        and sum(k.lower() == "kcpheadertype" for k in transport) == 1
    ):
        for key in ("vmesssecurity", "vlessencryption", "wgmtu"):
            del proto[key]
        del transport["KcpHeaderType"]
