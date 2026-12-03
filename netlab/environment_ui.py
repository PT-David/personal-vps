"""Set the current client environment or override the next run."""
from uuid import uuid4

from history import local_stamp
from run_context import TUN, tun_label
from terminal import Back


def environment_fields(environment):
    return (("接入网络", environment.get("network_name") or "未知"),
            ("TUN 声明", tun_label(environment.get("tun"))))


def edit_environment(store, ui, original=None, *, once=False):
    pending = dict(original if original is not None else store.environment())
    while True:
        ui.screen("本次环境覆写" if once else "接入网络与 TUN")
        ui.fields(environment_fields(pending))
        ui.field("来源", pending.get("source") or "尚未声明")
        if pending.get("updated_utc"):
            ui.field("确认时间", local_stamp(pending["updated_utc"]).replace("T", " ")[:16])
        action = ui.menu({"1": "TUN 开启", "2": "TUN 关闭", "3": "TUN 未知",
                          "4": "选择或登记接入网络", "s": "保存本次覆写" if once else "设为当前环境",
                          "0": "取消"}, compact=True)
        if action == "0":
            raise Back
        if action == "s":
            if once:
                from probes import utc_now
                return {**pending, "source": "用户单次声明", "updated_utc": utc_now()}
            return store.save_environment({**pending, "tun": pending.get("tun", "unknown")})
        if action != "4":
            pending["tun"] = dict(zip(("1", "2", "3"), TUN))[action]
            continue
        choices = {"new": "登记或按名称选择", "unknown": "未知"}
        choices.update(store.networks())
        try:
            selected = ui.choose("接入网络", choices, pending.get("network_id"))
            if selected == "new":
                name = ui.ask("接入网络名称（例如 家里 Wi-Fi）", back=True)
                if name:
                    known = next((key for key, value in choices.items() if key not in {"new", "unknown"}
                                  and value.casefold() == name.casefold()), None)
                    pending.update(network_id=known or uuid4().hex, network_name=name)
            elif selected == "unknown":
                pending.update(network_id=None, network_name=None)
            else:
                pending.update(network_id=selected, network_name=choices[selected])
        except Back:
            continue
