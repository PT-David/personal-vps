"""仅渲染 P2 的配置片段，不访问面板、数据库或网络，也不输出真实配置。"""

from copy import deepcopy
from ipaddress import IPv4Address
from secrets import token_hex, token_urlsafe
from uuid import uuid4


def render(*, home_outbound, inbound_tag, loopback_port, management_v4):
    """在可信端调用一次。management_v4 包括 LC 本机、出口、CS 与当前 HOME 的地址。"""
    if type(loopback_port) is not int or not 1024 <= loopback_port <= 65535:
        raise ValueError("invalid loopback port")
    if not inbound_tag or inbound_tag == "api":
        raise ValueError("check VLESS inbound tag")
    home = deepcopy(home_outbound)
    stream = home.get("streamSettings", {})
    if home.get("protocol") != "vless" or stream.get("security") != "reality":
        raise ValueError("expected HOME VLESS + REALITY")
    endpoint = home["settings"]["address"]
    if not isinstance(endpoint, str) or "." not in endpoint or endpoint.replace(".", "").isdigit():
        raise ValueError("use the verified provider domain")
    if home["settings"].get("flow") != "xtls-rprx-vision":
        raise ValueError("check the P1 flow")
    home["tag"] = "to-home"
    deny_ip = [
        "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
        "169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24", "192.168.0.0/16",
        "198.18.0.0/15", "224.0.0.0/3", "::/0",
    ]
    addresses = {str(IPv4Address(ip)) + "/32" for ip in management_v4}
    if not addresses:
        raise ValueError("missing protected addresses")
    deny_ip.extend(sorted(addresses))
    deny_names = [
        "domain:localhost", "domain:local", "domain:internal",
        "domain:home.arpa", "domain:ts.net", "full:" + endpoint,
    ]
    account = {"user": "local-" + token_hex(6), "pass": token_urlsafe(24)}
    local = "127.0.0.1"
    bridge = {
        "log": {"loglevel": "none", "access": "none"},
        "inbounds": [{
            "tag": "local-home", "protocol": "socks", "listen": local, "port": loopback_port,
            "settings": {"auth": "password", "accounts": [account], "udp": True, "ip": local},
        }],
        "outbounds": [{"protocol": "blackhole", "tag": "deny"}, home],
        "routing": {"domainStrategy": "AsIs", "rules": [
            {"type": "field", "ip": deny_ip, "outboundTag": "deny"},
            {"type": "field", "domain": deny_names, "outboundTag": "deny"},
            {"type": "field", "inboundTag": ["local-home"], "network": "tcp,udp",
             "outboundTag": "to-home"},
        ]},
    }
    identity = {"id": str(uuid4()), "email": "home-" + token_hex(6), "flow": "xtls-rprx-vision"}
    outbound = {
        "protocol": "socks", "tag": "lc-via-home",
        "settings": {"servers": [{
            "address": local, "port": loopback_port, "users": [deepcopy(account)],
        }]},
    }
    rules = [
        {"type": "field", "ruleTag": "home-identity", "inboundTag": [inbound_tag],
         "user": [identity["email"]], "outboundTag": outbound["tag"]},
        {"type": "field", "ruleTag": "home-guard", "user": [identity["email"]],
         "outboundTag": "blocked"},
    ]
    return bridge, identity, outbound, rules


def panel_template(original, outbound, rules):
    """仅适用于本次核对过的 3x-ui 模板结构。禁止重复合并或覆盖其他路由。"""
    result = deepcopy(original)
    routing = result["routing"]
    if routing.get("domainStrategy") != "AsIs":
        raise ValueError("review DNS strategy")
    if [(o["tag"], o["protocol"]) for o in result["outbounds"]] != [
        ("direct", "freedom"), ("blocked", "blackhole")
    ]:
        raise ValueError("review existing outbounds")
    if [r.get("outboundTag") for r in routing["rules"]] != ["api", "blocked", "blocked"]:
        raise ValueError("review existing rule order")
    result["outbounds"].append(deepcopy(outbound))
    routing["rules"].extend(deepcopy(rules))
    return result
