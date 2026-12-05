"""Per-run client declarations and the identity of effective test parameters."""
from hashlib import sha256
import json

TUN = {"on": "已开启", "off": "已关闭", "unknown": "未知"}
ENTRY_METHOD = "SOCKS5"
INGRESS = {"socks5": "显式 SOCKS5", "http_connect": "HTTP CONNECT"}
INGRESS_PREFERENCES = {"default": "跟随程序默认", **INGRESS}
INGRESS_MODES = {"socks5": "explicit_socks", "http_connect": "explicit_http_connect"}
TECHNICAL_FIELDS = (
    "device_id", "line_id", "node_id", "protocol", "transport", "hops", "port",
    "entry", "entry_port", "hy2_up_mbps", "hy2_down_mbps", "hy2_congestion", "transport_tag",
)


def resolve_ingress(settings, requested=None, default="socks5"):
    if requested is not None:
        if not isinstance(requested, str) or requested not in INGRESS:
            raise ValueError("请选择 SOCKS5 或 HTTP CONNECT。")
        return requested
    configured = settings.get("ingress")
    return configured if isinstance(configured, str) and configured in INGRESS else default


def common_ingress(settings, preference, default):
    if preference in INGRESS:
        return {"ingress": preference, "ingress_preference": preference, "ingress_source": "common"}
    declared = settings.get("ingress")
    if preference != "default" and isinstance(declared, str) and declared in INGRESS:
        return {"ingress": declared, "ingress_preference": declared, "ingress_source": "profile"}
    return {"ingress": default, "ingress_preference": "default", "ingress_source": "program_default"}


def current_ingress(store, profile, default, requested=None):
    if requested is not None:
        return resolve_ingress(profile["settings"], requested)
    preference = store.condition_ingresses().get(profile["id"])
    return common_ingress(profile["settings"], preference, default)["ingress"]


def condition_token(profile, ingress, environment):
    identity = [profile["id"], profile["revision"], ingress,
                *(environment.get(key) for key in ("network_id", "network_name", "tun"))]
    return sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()


def ingress_mode(method):
    return INGRESS_MODES[method]


def ingress_label(method):
    return INGRESS.get(method, "未记录")


def recorded_ingress(details):
    method = details.get("entry_method")
    if isinstance(method, str) and method in INGRESS:
        return method
    # Previous releases always used SOCKS5, even for profiles declared as Mixed or HTTP.
    return "http_connect" if details.get("mode") == "explicit_http_connect" else "socks5"


def parameter_id(settings):
    fields = [settings.get(field, "unknown" if field in {"hy2_up_mbps", "hy2_down_mbps"} else None)
              for field in TECHNICAL_FIELDS if settings.get("protocol") == "hysteria2" or not field.startswith("hy2_")]
    fields = [float(value) if type(value) is int else value for value in fields]
    return sha256(json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def effective_environment(run):
    if "environment" in run.get("details", {}):
        return run["details"]["environment"]
    settings = run["settings"]
    return {"network_id": settings.get("network_id"), "network_name": settings.get("network_name"),
            "tun": settings.get("tun"), "source": "旧档案快照"}


def replay_environment(run):
    environment = effective_environment(run)
    environment = dict(environment) if isinstance(environment, dict) else {}
    if not isinstance(environment.get("tun"), str) or environment["tun"] not in TUN:
        environment["tun"] = "unknown"
    return environment


def replay_profile(run):
    return {"id": run["profile_id"], "revision": run["revision"], "settings": run["settings"], "active": True,
            "run_ingress": recorded_ingress(run["details"]), "repeat_run_id": run["id"]}


def tun_label(value):
    return TUN.get(value, "未知")
