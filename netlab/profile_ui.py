"""Staged profile editing. Only an explicit save writes a new snapshot."""
from uuid import uuid4

from environment_ui import environment_fields
from profile_service import DEVICE, INGRESS_CHOICES, PACKAGE, PROXY_MODES, apply_fields, change_vps, fresh_settings, node_snapshot, validate_field
from profiles import PROTOCOLS, TRANSPORTS, protocol_label
from terminal import Back, columns


NODE = ("node_id", "node_name")
FIELDS = {
    "name": ("线路名称", "用于区分档案，例如 CS 日常", None),
    "protocol": ("代理协议", "代理客户端里选中的协议", None),
    "port": ("本地代理端口", "代理客户端在这台电脑监听的端口，例如 10808。可使用 Mixed、SOCKS5 或 HTTP 监听。", None),
    "proxy_mode": ("本地入口类型", "代理客户端声明的监听类型", None),
    "ingress": ("默认检测入口", "可选 SOCKS5 或 HTTP CONNECT，也可采用程序默认", None),
    "hy2_up_mbps": ("HY2 客户端上传带宽", "客户端参数，auto 表示自动，? 表示未知，0 按原样记录，- 表示未设置", "Mbps"),
    "hy2_down_mbps": ("HY2 客户端下载带宽", "客户端参数，auto 表示自动，? 表示未知，0 按原样记录，- 表示未设置", "Mbps"),
    "hy2_congestion": ("拥塞控制声明", "记录你了解的客户端配置，例如 BBR；实际控制器未经核验", None),
    "transport_tag": ("传输配置标签", "区分实际传输参数的简短标签，例如 XHTTP mode=auto", None),
    "variant_note": ("参数版本备注", "供辨识的备注，例如晚间测试", None),
    "transport": ("底层传输", "TCP、WebSocket 或 QUIC 等，以节点设置为准", None),
    "entry": ("入口 IP", "可获准探测的入口 IPv4／IPv6 地址", None),
    "entry_port": ("入口端口", "实际入口端口，与本地 SOCKS 端口不同", None),
    "entry_allowed": ("入口探测授权", "仅在允许探测已填入口时启用", None),
    "device_name": ("VPS 名称", "档案关联的 VPS，例如 CS", None),
    "device_region": ("VPS 地区", "服务器所在地区，例如香港", None),
    "device_role": ("VPS 角色", "例如单跳代理、入口或出口", None),
    "network_name": ("接入网络名称", "运行 NetLab 的电脑所在网络，例如家里 Wi-Fi", None),
    "connection_environment": ("接入环境", "例如有线、家庭 Wi-Fi 或手机热点", None),
    "node_name": ("节点名称", "代理客户端中的备注，例如 CS HY2", None),
    "nominal_down_mbps": ("套餐标称下行", "套餐标称的下行带宽", "Mbps"),
    "nominal_up_mbps": ("套餐标称上行", "套餐标称的上行带宽", "Mbps"),
    "shared_capacity_mbps": ("共享容量", "多个用户或线路共用的速率上限", "Mbps"),
    "shared_quota_gb": ("共享流量配额", "多个用户或线路共用的流量总量", "GB"),
}
GROUPS = {
    "1": ("基本线路", ("name", "protocol", "port", "proxy_mode", "transport", "entry", "entry_port", "entry_allowed", "ingress")),
    "2": ("VPS 设备", DEVICE[1:]),
    "3": ("连接参数", ("variant_note", "transport_tag", "hy2_up_mbps", "hy2_down_mbps", "hy2_congestion")),
    "4": ("节点与配置", NODE[1:]),
    "5": ("套餐参数", PACKAGE),
}
IDENTITIES = {"2": DEVICE, "4": NODE}
CATALOG = {
    "基本线路": {"name": "日常使用的线路名称", "protocol": "客户端配置的代理协议"},
    "本地连接": {"port": "本机监听端口，例如 10808", "proxy_mode": "客户端声明的监听类型"},
    "VPS": {"device_name": "关联服务器，例如 CS", "device_region": "服务器所在地区",
            "device_role": "例如单跳代理、入口或出口"},
    "节点与协议参数": {"node_name": "代理客户端中的节点备注", "transport": "例如 QUIC 或 TCP",
                       "transport_tag": "例如 XHTTP mode=auto", "hy2_up_mbps": "客户端上传设置",
                       "hy2_down_mbps": "客户端下载设置", "hy2_congestion": "客户端声明，例如 BBR"},
    "入口探测授权": {"entry": "指定入口的 IPv4 或 IPv6", "entry_port": "指定入口的服务端口",
                     "entry_allowed": "仅针对当前入口"},
    "套餐": {"nominal_down_mbps": "套餐下行带宽", "nominal_up_mbps": "套餐上行带宽",
             "shared_capacity_mbps": "多用户或线路共用容量", "shared_quota_gb": "共用流量总额度"},
    "备注": {"variant_note": "例如晚间测试，便于辨认版本"},
    "检测入口": {"ingress": "SOCKS5、HTTP CONNECT 或程序默认"},
    "全局接入环境": {"network_name": "本机接入网络，主菜单可设置", "tun": "本机 TUN 声明，主菜单可设置"},
}
GLOBAL_FIELDS = {"network_name", "tun"}
FIELD_NUMBERS = {field: str(index) for index, field in enumerate(
    (field for section in CATALOG.values() for field in section if field not in GLOBAL_FIELDS), 10)}


def port_number(text):
    return validate_field("port", text, {})


def choose_profile(store, ui, *, active_only=False):
    profiles = store.profiles(active_only=active_only)
    if not profiles:
        raise ValueError("没有可选档案。请在管理档案中创建或启用。")
    query = ""
    page = 0
    archived = False
    while True:
        candidates = [p for p in profiles if p["active"] != archived and
                      query.casefold() in p["settings"]["name"].casefold()]
        size = max(1, min(8, (ui.height - 11) // (5 if ui.width < 60 or ui.console is None else 2)))
        page = min(page, max(0, (len(candidates) - 1) // size))
        visible = candidates[page * size:(page + 1) * size]
        ui.screen("归档档案" if archived else "选择档案")
        ui.field("名称筛选", query or "全部")
        if visible:
            ui.table(("编号", "档案名称", "协议", "VPS", "收藏"), [
                (str(i), p["settings"]["name"], protocol_label(p["settings"]),
                 p["settings"].get("device_name") or "未设置", "已收藏" if p["favorite"] else "普通")
                for i, p in enumerate(visible, 1)], card_below=60)
        else:
            ui.write("没有符合条件的档案。", indent=2)
        options = {}
        options["f"] = "按名称查找"
        if not active_only:
            options["a"] = "查看活动档案" if archived else "查看归档"
        if page:
            options["p"] = "上一页"
        if (page + 1) * size < len(candidates):
            options["n"] = "下一页"
        options["0"] = "返回"
        action = ui.menu(options, "1" if visible else "0", label="输入档案编号或命令",
                         direct={str(i) for i in range(1, len(visible) + 1)})
        if action == "0":
            raise Back
        if action == "a":
            archived, page = not archived, 0
        elif action == "f":
            try:
                query = ui.ask("输入名称的一部分，留空查看全部", back=True)
                page = 0
            except Back:
                continue
        elif action in {"n", "p"}:
            page += 1 if action == "n" else -1
        else:
            return visible[int(action) - 1]


def display_value(config, field):
    value = config.get(field)
    if field == "protocol":
        return protocol_label(config)
    if field == "transport":
        return TRANSPORTS.get(value, TRANSPORTS["unknown"])[0]
    if field == "entry_allowed":
        return "已授权" if value else "未授权"
    if field == "ingress":
        return INGRESS_CHOICES.get(value, INGRESS_CHOICES["default"])
    if field == "proxy_mode":
        return PROXY_MODES.get(value, "未知")
    if value == "unknown" or field in {"hy2_up_mbps", "hy2_down_mbps"} and field not in config:
        return "未知"
    if value in (None, ""):
        return "未设置"
    if value == "auto":
        return "自动"
    unit = FIELDS[field][2]
    return f"{value} {unit}" if unit else str(value)


def choose_protocol(ui, current=None):
    return ui.choose("标准协议", {key: value.name for key, value in PROTOCOLS.items()}, current or "other")


def update_field(ui, config, field):
    label, help_text, unit = FIELDS[field]
    ui.screen("编辑字段", label)
    ui.write(help_text + (f"（{unit}）" if unit else ""), indent=2)
    ui.field("当前值", display_value(config, field))
    old = config.get(field, "unknown" if field in {"hy2_up_mbps", "hy2_down_mbps"} else None)
    if field == "protocol":
        value = choose_protocol(ui, old)
    elif field == "transport":
        choices = {key: TRANSPORTS[key][0] for key in PROTOCOLS[config["protocol"]].transports}
        value = ui.choose(label, choices, old)
    elif field == "ingress":
        value = ui.choose(label, INGRESS_CHOICES, old or "default")
    elif field == "proxy_mode":
        value = ui.choose(label, PROXY_MODES, old or "unknown")
    elif field == "entry_allowed":
        if not config.get("entry"):
            raise ValueError("请先填写入口 IP。")
        value = ui.choose(label, {False: "未授权", True: "允许探测"}, bool(old))
    else:
        hint = "回车保留" if field in {"name", "port"} else "回车保留，- 清空"
        default = str(old) if old not in (None, "") else ""
        value = ui.ask(f"{label}（{hint}）", default, lambda raw: validate_field(field, raw, config), back=True)
    if value != old and not (old is None and value == ""):
        config.update(apply_fields(config, {field: value}))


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
    options.update({value: snapshot.get(label) or f"未命名（{snapshot['name']}）"
                    for value, snapshot in available.items()})
    ui.screen(f"更换{title}", "历史使用原配置快照。")
    choice = ui.choose("新身份", options)
    source = None if choice == "new" else available[choice]
    if fields == DEVICE:
        config.update(change_vps(config, source))
        return
    config.update({field: (source or {}).get(field) for field in fields})
    if source is None:
        config[key] = uuid4().hex
    config.update(entry="", entry_port=None, entry_allowed=False, hops=[config["node_id"]])


def edit_group(store, ui, pending, key):
    title, fields = GROUPS[key]
    fields = tuple(field for field in fields if not field.startswith("hy2_") or pending["protocol"] == "hysteria2")
    note = None
    while True:
        explanation = {
            "2": "VPS 是这个档案关联的服务器。",
            "3": "先在代理客户端应用实际参数，再在此填写声明。",
            "4": "节点是代理客户端配置的具体入口。",
            "5": "套餐单位见各字段，不确定可以留空。",
        }.get(key)
        ui.screen(title, explanation, note)
        note = None
        if ui.width < 54 or ui.console is None:
            for index, field in enumerate(fields, 1):
                ui.field(f"[{index}] {FIELDS[field][0]}", display_value(pending, field))
        else:
            ui.table(("编号", "字段", "当前值"), [(index, FIELDS[field][0], display_value(pending, field))
                      for index, field in enumerate(fields, 1)])
        options = {}
        if key in IDENTITIES:
            options["r"] = "更换" + {"2": " VPS", "4": "节点"}[key]
        options["0"] = "返回"
        choice = ui.menu(options, label="输入字段编号或命令",
                         direct={str(index) for index in range(1, len(fields) + 1)})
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
        if field in config and (previous is None and field in ("name", "protocol", "port")
                                or previous is not None and display_value(config, field) != display_value(old, field)):
            value = display_value(config, field)
            if previous:
                value = display_value(old, field) + " → " + value
            changed.append((FIELDS[field][0], value))
    for field, label in (("device_id", "VPS 身份"), ("network_id", "接入网络身份"), ("node_id", "节点身份")):
        if previous and old.get(field) != config.get(field):
            changed.append((label, "更换"))
    if not changed:
        ui.write("没有更改。", indent=2)
    ui.fields(changed)
    if ui.menu({"1": "保存", "0": "取消保存"}, "0") != "1":
        raise Back
    return store.save_profile(node_snapshot(config, old) if previous else config, previous)


def new_profile(store, ui):
    ui.screen("快捷建档", "填写线路名称、代理协议和本地代理端口即可。")
    config = {**fresh_settings(), "tun": "未知"}
    name = ui.ask("线路名称", config["name"], lambda raw: validate_field("name", raw, config), back=True)
    protocol = choose_protocol(ui)
    port = ui.ask("本地代理端口", str(config["port"]), port_number, back=True)
    return confirm_save(store, ui, apply_fields(config, {"name": name, "protocol": protocol, "port": port}), None)


def catalog_rows(config, environment, query=""):
    current_environment = dict(environment_fields(environment))
    rows = []
    for title, fields in CATALOG.items():
        for field, help_text in fields.items():
            if field == "tun":
                label, unit, value = "TUN 声明", None, current_environment["TUN 声明"]
            else:
                label, _, unit = FIELDS[field]
                if field == "network_name":
                    value = current_environment["接入网络"]
                elif field.startswith("hy2_") and config["protocol"] != "hysteria2":
                    value = "不适用"
                    help_text = "仅适用 Hysteria 2"
                else:
                    value = display_value(config, field)
            if query.casefold() in f"{label} {field} {help_text} {title} {unit or ''}".casefold():
                rows.append((title, field, label, value, f"{help_text}（{unit}）" if unit else help_text))
    return rows


def field_marker(field):
    return f"[{FIELD_NUMBERS[field]}] " if field in FIELD_NUMBERS else ""


def profile_pages(ui, rows, query):
    pages = []
    current = []
    cost = 0
    for row in rows:
        section, field, label, value, help_text = row
        if ui.width < 64 or ui.console is None:
            title = f"{field_marker(field)}{label}  {value}"
            lines = (columns(title) - 1) // (ui.width - 2) + 1
            lines += (columns(help_text) - 1) // (ui.width - 4) + 1
        else:
            lines = max(1, (columns(help_text) - 1) // max(16, ui.width - 50) + 1,
                        (columns(value) - 1) // 18 + 1)
        if current and ((not query and section != current[0][0]) or cost + lines > max(3, ui.height - 14)):
            pages.append(current)
            current, cost = [], 0
        current.append(row)
        cost += lines
    return [*pages, current]


def edit_profile(store, ui, profile):
    config = dict(profile["settings"])
    query = ""
    note = None
    page = 0
    while True:
        pages = profile_pages(ui, catalog_rows(config, store.environment(), query), query)
        page = min(page, len(pages) - 1)
        rows = pages[page]
        section = f"搜索「{query}」" if query else rows[0][0]
        ui.screen("完整档案预览", f"{config['name']} / {section}  {page + 1}/{len(pages)}", note)
        note = None
        if not rows:
            ui.write("没有匹配字段。", indent=2)
        elif ui.width >= 64 and ui.console is not None:
            ui.table(("编号", "字段", "当前值", "含义和单位"), [
                (FIELD_NUMBERS.get(field, ""), label, value, hint) for _, field, label, value, hint in rows], card_below=64)
        else:
            for _, field, label, value, hint in rows:
                ui.write(f"{field_marker(field)}{label}  {value}", "heading", indent=2)
                ui.write(hint, indent=4)
        editable = {FIELD_NUMBERS[field]: field for _, field, _, _, _ in rows
                    if field in FIELD_NUMBERS and (not field.startswith("hy2_") or config["protocol"] == "hysteria2")}
        actions = {}
        if page:
            actions["p"] = "上一页"
        if page + 1 < len(pages):
            actions["n"] = "下一页"
        actions["f"] = "搜索字段"
        if section == "VPS":
            actions["v"] = "更换 VPS"
        if section == "节点与协议参数":
            actions["j"] = "更换节点"
        actions.update({"s": "预览更改并保存", "0": "返回（放弃更改）"})
        choice = ui.menu(actions, direct={*editable, *GROUPS}, label="输入字段编号或命令")
        try:
            if choice == "0":
                raise Back
            if choice == "s":
                return confirm_save(store, ui, config, profile)
            if choice == "f":
                query = ui.ask("字段名，例如 IP、端口、带宽、TUN", back=True)
                page = 0
            elif choice in {"p", "n"}:
                page += 1 if choice == "n" else -1
            elif choice in {"v", "j"}:
                replace_identity(store, ui, config, DEVICE if choice == "v" else NODE,
                                 "VPS" if choice == "v" else "节点")
            elif choice in GROUPS:
                edit_group(store, ui, config, choice)
            else:
                update_field(ui, config, editable[choice])
        except Back:
            if choice == "0":
                raise
        except ValueError as error:
            note = str(error)


def prepare_variant(store, ui, profile, *, temporary=False):
    original = profile["settings"]
    config = dict(original)
    ui.screen("临时参数测试" if temporary else "复制已有档案")
    ui.fields((("模板", original["name"]), ("VPS", original.get("device_name") or "未设置"),
               ("代理协议", protocol_label(original)), ("本地代理端口", original["port"])))
    ui.write("默认使用模板的 VPS、线路、节点和连接参数。", indent=2)
    if not temporary:
        config["name"] = ui.ask("档案名称", original["name"] + " 副本",
                                lambda raw: validate_field("name", raw, config), back=True)
        identity = ui.menu({"1": "沿用模板 VPS", "2": "选择或创建其他 VPS", "0": "取消"}, "1", compact=True)
        if identity == "0":
            raise Back
        if identity == "2":
            replace_identity(store, ui, config, DEVICE, "VPS")
            if not config.get("device_name"):
                config["device_name"] = ui.ask("VPS 名称", convert=lambda raw: validate_field("device_name", raw, config),
                                               back=True)
    while True:
        ui.screen("参数差异预览")
        ui.field("档案名称", config["name"])
        for field in ("device_name", "entry", "hy2_up_mbps", "hy2_down_mbps", "hy2_congestion",
                      "transport_tag", "variant_note"):
            if display_value(config, field) != display_value(original, field):
                ui.field(FIELDS[field][0], f"{display_value(original, field)} → {display_value(config, field)}")
        if config.get("device_id") != original.get("device_id"):
            ui.field("VPS 关联", "已更换")
        ui.write("先在代理客户端选定线路并应用对应参数，再确认快测。", indent=2)
        action = ui.menu({"1": "编辑连接参数", "2": "确认临时快测" if temporary else "保存为常用档案", "0": "取消"},
                         compact=True)
        if action == "0":
            raise Back
        if action == "1":
            edit_group(store, ui, config, "3")
            continue
        if config.get("entry_allowed"):
            keep = ui.menu({"1": "保留同一入口的探测许可", "2": "关闭入口探测", "0": "取消"}, "2")
            if keep == "0":
                raise Back
            config["entry_allowed"] = keep == "1"
        if temporary:
            if config == original:
                return profile
            return {**profile, "settings": config, "template_revision": profile["revision"], "revision": uuid4().hex}
        return store.save_profile(config, None, select=False)
