"""Staged profile editing. Only an explicit save writes a new snapshot."""
import ipaddress
from math import isfinite
from uuid import uuid4

from profiles import PROTOCOLS, TRANSPORTS, normalize_settings, protocol_label
from terminal import Back


DEVICE = ("device_id", "device_name", "device_region", "device_role")
NETWORK = ("network_id", "network_name", "connection_environment")
NODE = ("node_id", "node_name")
FIELDS = {
    "name": ("线路名称", "用于区分档案，例如 CS 日常", None),
    "protocol": ("代理协议", "代理客户端里选中的协议", None),
    "port": ("本地 SOCKS 端口", "代理客户端在这台电脑监听的端口，例如 10808", None),
    "tun": ("TUN 状态", "按代理客户端的实际设置选择", None),
    "transport": ("底层传输", "TCP、WebSocket 或 QUIC 等，以节点设置为准", None),
    "entry": ("入口地址", "可获准探测的入口 IPv4／IPv6 地址", None),
    "entry_port": ("入口端口", "实际入口端口，与本地 SOCKS 端口不同", None),
    "entry_allowed": ("入口探测授权", "仅在允许探测已填入口时启用", None),
    "device_name": ("VPS 名称", "档案关联的 VPS，例如 CS", None),
    "device_region": ("VPS 地区", "服务器所在地区，例如香港", None),
    "device_role": ("VPS 角色", "例如单跳代理、入口或出口", None),
    "network_name": ("接入网络名称", "运行 NetLab 的电脑所在网络，例如家里 Wi-Fi", None),
    "connection_environment": ("接入环境", "例如有线、家庭 Wi-Fi 或手机热点", None),
    "node_name": ("节点名称", "代理客户端中的备注，例如 CS HY2", None),
    "nominal_down_mbps": ("标称下行", "套餐标称的下行速率", "Mbps"),
    "nominal_up_mbps": ("标称上行", "套餐标称的上行速率", "Mbps"),
    "shared_capacity_mbps": ("共享容量", "多个用户或线路共用的速率上限", "Mbps"),
    "shared_quota_gb": ("共享流量配额", "多个用户或线路共用的流量总量", "GB"),
}
GROUPS = {
    "1": ("基本线路", ("name", "protocol", "port", "tun", "transport", "entry", "entry_port", "entry_allowed")),
    "2": ("VPS／设备", DEVICE[1:]),
    "3": ("客户端接入环境", NETWORK[1:]),
    "4": ("节点与配置", NODE[1:]),
    "5": ("套餐参数", ("nominal_down_mbps", "nominal_up_mbps", "shared_capacity_mbps", "shared_quota_gb")),
}
IDENTITIES = {"2": DEVICE, "3": NETWORK, "4": NODE}


def port_number(text):
    try:
        port = int(text)
    except (ValueError, TypeError):
        port = 0
    if not 1 <= port <= 65535:
        raise ValueError("请输入 1–65535 之间的端口。")
    return port


def choose_profile(store, ui, *, active_only=False):
    profiles = store.profiles(active_only=active_only)
    if not profiles:
        raise ValueError("没有可选档案。请在管理档案中创建或启用。")
    labels = {}
    for profile in profiles:
        config = profile["settings"]
        state = "" if profile["active"] else " · 停用"
        labels[profile["id"]] = (
            f"{config['name']} · {protocol_label(config)} · SOCKS {config['port']}{state}"
        )
    ui.screen("选择档案")
    selected = ui.choose("档案", labels, profiles[0]["id"])
    return next(profile for profile in profiles if profile["id"] == selected)


def display_value(config, field):
    value = config.get(field)
    if field == "protocol":
        return protocol_label(config)
    if field == "transport":
        return TRANSPORTS[value][0]
    if field == "entry_allowed":
        return "已授权" if value else "未授权"
    if value in (None, ""):
        return "未知"
    unit = FIELDS[field][2]
    return f"{value} {unit}" if unit else str(value)


def choose_protocol(ui, current=None):
    return ui.choose("标准协议", {key: value.name for key, value in PROTOCOLS.items()}, current or "other")


def update_field(ui, config, field):
    label, help_text, unit = FIELDS[field]
    ui.screen("编辑 " + label, help_text + (f"（{unit}）" if unit else ""))
    old = config.get(field)
    if field == "protocol":
        protocol = choose_protocol(ui, old)
        if protocol != old:
            config.update(protocol=protocol, protocol_raw=protocol, transport=PROTOCOLS[protocol].transports[0])
        return
    if field == "transport":
        choices = {key: TRANSPORTS[key][0] for key in PROTOCOLS[config["protocol"]].transports}
        config[field] = ui.choose(label, choices, old)
        return
    if field == "tun":
        config[field] = ui.choose(label, {"未知": "未知", "on": "已开启", "off": "已关闭"}, old or "未知")
        return
    if field == "entry_allowed":
        if not config.get("entry"):
            raise ValueError("请先填写入口地址。")
        config[field] = ui.choose(label, {False: "未授权", True: "允许探测",}, bool(old))
        return

    def parse(value):
        if field in ("name", "port") and value in ("", "-"):
            raise ValueError("这个字段为必填项。")
        if value in ("", "-"):
            return None if field != "entry" else ""
        if field in {"port", "entry_port"}:
            return port_number(value)
        if field == "entry":
            try:
                return str(ipaddress.ip_address(value))
            except ValueError:
                raise ValueError("请输入 IPv4 或 IPv6 地址。") from None
        if unit:
            try:
                result = float(value)
            except ValueError:
                result = -1
            if not isfinite(result) or result < 0:
                raise ValueError(f"请输入非负数字（{unit}），或用 - 清空。")
            return result
        return value

    hint = "回车保留" if field in ("name", "port") else "回车保留，- 清空"
    updated = ui.ask(f"{label}（{hint}）", str(old) if old not in (None, "") else "", parse, back=True)
    if updated == old or old is None and updated == "":
        return
    config[field] = updated
    if field == "entry":
        config["entry_allowed"] = False


def replace_identity(store, ui, config, fields, title):
    key, label = fields[:2]
    available = {}
    for item in store.profiles():
        other = item["settings"]
        compatible_node = fields != NODE or all(
            other.get(field) == config.get(field) for field in ("device_id", "protocol", "transport")
        )
        if compatible_node and other.get(key) and other[key] != config.get(key):
            available.setdefault(other[key], other)
    options = {"new": "创建新的身份"}
    options.update({value: snapshot.get(label) or f"未命名 · {snapshot['name']}"
                    for value, snapshot in available.items()})
    ui.screen(f"更换{title}", "历史使用原配置快照。")
    choice = ui.choose("新身份", options)
    if choice == "new":
        config.update({field: None for field in fields})
        config[key] = uuid4().hex
    else:
        config.update({field: available[choice].get(field) for field in fields})
    if fields in (DEVICE, NODE):
        if fields == DEVICE:
            config.update(node_id=uuid4().hex, node_name=None)
        config.update(entry="", entry_port=None, entry_allowed=False, hops=[config["node_id"]])


def edit_group(store, ui, pending, key):
    title, fields = GROUPS[key]
    note = None
    while True:
        explanation = {
            "2": "VPS 是这个档案关联的服务器。",
            "3": "接入网络是运行 NetLab 的电脑所在网络。",
            "4": "节点是代理客户端配置的具体入口。",
            "5": "套餐单位见各字段，不确定可以留空。",
        }.get(key)
        ui.screen(title, explanation, note)
        note = None
        options = {str(index): f"{FIELDS[field][0]} · {display_value(pending, field)}"
                   for index, field in enumerate(fields, 1)}
        if key in IDENTITIES:
            options["r"] = "更换" + {"2": " VPS", "3": "接入网络", "4": "节点"}[key]
        options["0"] = "返回"
        choice = ui.menu(options)
        try:
            if choice == "0":
                return
            if choice == "r":
                replace_identity(store, ui, pending, IDENTITIES[key], title)
            else:
                update_field(ui, pending, fields[int(choice) - 1])
        except Back:
            continue
        except ValueError as error:
            note = str(error)


def confirm_save(store, ui, config, previous):
    old = previous["settings"] if previous else {}
    ui.screen("保存预览", "当前操作将在本地保存一个配置快照。")
    changed = []
    for field in FIELDS:
        if field in config and (previous is None and field in ("name", "protocol", "port", "tun")
                                or previous is not None and config.get(field) != old.get(field)):
            value = display_value(config, field)
            if previous:
                value = display_value(old, field) + " → " + value
            changed.append((FIELDS[field][0], value))
    for field, label in (("device_id", "VPS 身份"), ("network_id", "接入网络身份"), ("node_id", "节点身份")):
        if previous and old.get(field) != config.get(field):
            changed.append((label, "更换"))
    if not changed:
        ui.write("没有更改。", indent=2)
    for label, value in changed:
        ui.field(label, value)
    if ui.menu({"1": "保存", "0": "取消保存"}, "0") != "1":
        raise Back
    if previous and config.get("node_id") == old.get("node_id") and any(
            config.get(key) != old.get(key) for key in ("protocol", "transport", "entry", "entry_port")):
        config["node_id"] = uuid4().hex
        config["hops"] = [config["node_id"]]
    return store.save_profile(normalize_settings(config), previous)


def new_profile(store, ui):
    ui.screen("快捷建档", "只需线路名称、协议、本地 SOCKS 端口。")
    name = ui.ask("线路名称", "当前线路", back=True)
    protocol = choose_protocol(ui)
    port = ui.ask("本地 SOCKS 端口", "10808", port_number, back=True)
    selected = store.latest_profile()
    inherited = selected["settings"] if selected else {}
    config = {field: inherited[field] for field in (*DEVICE, *NETWORK) if field in inherited}
    node = uuid4().hex
    config.update(name=name, protocol=protocol, protocol_raw=protocol, port=port, tun="未知",
                  device_id=config.get("device_id") or uuid4().hex,
                  network_id=config.get("network_id") or uuid4().hex,
                  line_id=uuid4().hex, node_id=node, hops=[node], entry="", entry_port=None, entry_allowed=False)
    return confirm_save(store, ui, normalize_settings(config), None)


def edit_profile(store, ui, profile):
    config = dict(profile["settings"])
    while True:
        summary = f"{config['name']} · {protocol_label(config)}\nSOCKS {config['port']} · TUN {config.get('tun') or '未知'}"
        ui.screen("编辑档案", summary)
        options = {key: details[0] for key, details in GROUPS.items()}
        options.update({"s": "预览并保存", "0": "放弃更改"})
        action = ui.menu(options, "1")
        if action == "0":
            raise Back
        if action == "s":
            try:
                return confirm_save(store, ui, config, profile)
            except Back:
                continue
        edit_group(store, ui, config, action)
