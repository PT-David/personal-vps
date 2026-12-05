"""Portable NetLab business operations used by the local clients."""
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
import os
import re
import sqlite3
from threading import Event, Lock, Thread
from uuid import uuid4

from backup import create_backup, restore_backup
from diagnostics import REASON, THRESHOLDS, read_analysis
from https_probe import ALL_STAGE_LABELS
from report import gateway_reason_text, icmp_result_text
from history import download_sample
from local_check import local_check
from local_lock import Busy, FileLease
from monitor import Monitor
from preferences import monitor_defaults, read_preferences
from service_activity import ServiceActivity
from profile_delete import compact_database, deletion_plan, remove_profile
from profile_service import EDITABLE, apply_fields, change_vps, choices_for, fresh_settings, node_snapshot
from profiles import PROTOCOLS
from quick_summary import quick_summary
from run_context import (INGRESS, INGRESS_PREFERENCES, TUN, common_ingress, condition_token, current_ingress,
                         effective_environment, parameter_id, recorded_ingress, replay_environment, replay_profile,
                         resolve_ingress)
from share_export import export_run


def require_flag(payload, key, message):
    if payload.get(key) is not True:
        raise ValueError(message)


def make_environment(store, raw, *, once=False):
    if not isinstance(raw, dict) or raw.keys() - {"network_name", "tun"}:
        raise ValueError("接入环境格式无效。")
    name = raw.get("network_name", "")
    if name is None:
        name = ""
    tun = raw.get("tun", "unknown")
    if (not isinstance(name, str) or len(name) > 100 or any(ord(char) < 32 for char in name)
            or not isinstance(tun, str) or tun not in TUN):
        raise ValueError("接入网络或 TUN 声明无效。")
    name = name.strip()
    known = next((key for key, label in store.networks().items() if label.casefold() == name.casefold()), None)
    environment = {"network_name": name or None, "network_id": (known or uuid4().hex) if name else None, "tun": tun}
    if once:
        return {**environment, "source": "用户单次声明", "updated_utc": datetime.now(timezone.utc).isoformat()}
    return store.save_environment(environment)


def fields_catalog():
    from profile_ui import FIELDS
    field_groups = {
        "基本线路": ("name", "protocol", "transport"),
        "本地连接": ("port", "proxy_mode", "ingress"),
        "VPS 设备": ("device_name", "device_region", "device_role"),
        "节点与协议参数": ("node_name", "hy2_up_mbps", "hy2_down_mbps", "hy2_congestion", "transport_tag"),
        "入口探测授权": ("entry", "entry_port", "entry_allowed"),
        "VPS 套餐": ("nominal_down_mbps", "nominal_up_mbps", "shared_capacity_mbps", "shared_quota_gb"),
        "备注": ("variant_note",),
    }
    return [
        {"key": key, "label": FIELDS[key][0], "help": FIELDS[key][1], "unit": FIELDS[key][2], "group": group,
         "choices": choices_for(key), "applies": ["hysteria2"] if key.startswith("hy2_") else None}
        for group, keys in field_groups.items() for key in keys
    ]


def public_profile(profile):
    return {**profile, "settings": {key: value for key, value in profile["settings"].items() if key in EDITABLE},
            "parameter_id": parameter_id(profile["settings"]), "device_id": profile["settings"].get("device_id")}


def condition_snapshot(profile, environment, ingress):
    public = public_profile(profile)
    return {"profile_id": profile["id"], "revision": profile["revision"], "ingress": ingress,
            "environment": environment, "settings": public["settings"], "parameter_id": public["parameter_id"]}


def public_sample(sample):
    keys = ("target", "status", "sample_id", "utc", "http", "error", "socks_handshake", "expected_bytes",
            "actual_bytes", "ttfb_s", "total_s", "wall_s", "rtt_ms", "mbps", "icmp_code", "method",
            "family", "country", "edge", "system_code", "failure_stage", "failure_stage_label", "icmp_evidence", "entry_method")
    public = {key: sample[key] for key in keys if key in sample}
    if sample["target"] == "gateway_icmp":
        public["icmp_result_label"] = icmp_result_text(sample)
    if sample.get("stages"):
        public["stages"] = [{key: stage[key] for key in ("key", "label", "status", "elapsed_ms", "code", "error")
                             if key in stage} for stage in sample["stages"] if stage.get("key") in ALL_STAGE_LABELS]
    from quick_summary import HTTPS_KEYS
    from probes import QUICK_DOWNLOAD, QUICK_LIGHT
    targets = {item.key: item.url for item in (*QUICK_LIGHT, QUICK_DOWNLOAD)}
    if sample["target"] in HTTPS_KEYS and sample.get("target_url") == targets[sample["target"]]:
        public["target_url"] = sample["target_url"]
    return public


class Jobs:
    def __init__(self):
        self.guard = Lock()
        self.cancel = Event()
        self.worker = None
        self.current = None

    def view(self):
        with self.guard:
            return dict(self.current) if self.current else None

    def start(self, kind, task, *, conditions=None):
        with self.guard:
            if self.worker and self.worker.is_alive():
                raise Busy("本地已有一个任务正在运行。")
            job_id = uuid4().hex
            self.current = {"id": job_id, "kind": kind, "status": "running", "stage": "正在准备", "run_id": None}
            if conditions is not None:
                self.current["conditions"] = conditions
            self.cancel = Event()

            def progress(message):
                with self.guard:
                    self.current["stage"] = message[:240]
                    self.current["message"] = message[:240]

            def execute():
                try:
                    final = task(progress, self.cancel)
                except (ValueError, OSError, sqlite3.Error) as error:
                    final = {"status": "failed", "message": str(error)[:240]}
                except Exception as error:
                    final = {"status": "failed", "message": f"内部错误 {type(error).__name__}，请查看离线证据。"}
                with self.guard:
                    self.current.update(final)

            self.worker = Thread(target=execute, daemon=True, name=f"netlab-{kind}")
            self.worker.start()
        return self.view()

    def stop(self, identifier=None):
        with self.guard:
            if not self.current or self.current["status"] != "running" or (
                    identifier and identifier != self.current["id"]):
                return False
            self.cancel.set()
            self.current["message"] = "正在取消并保存已取得的证据。"
            return True

    def wait(self, seconds):
        worker = self.worker
        if worker:
            worker.join(seconds)


class Services:
    def __init__(self, store, version, run):
        self.store = store
        self.version = version
        self.run = run
        self.jobs = Jobs()
        self.monitor = Monitor(store)
        self.activity = ServiceActivity()

    def active_job(self):
        job = self.jobs.view()
        return job if job and job.get("status") == "running" else None

    def active_monitor(self):
        thread = self.monitor.thread
        return bool(thread and thread.is_alive())

    def runtime_state(self):
        return self.activity.state(monitor=self.active_monitor(), job=self.active_job())

    def start_monitor(self, data):
        require_flag(data, "confirmed", "请确认本次目标、时间、间隔和流量预算。")
        if {"settings", "repeat_run_id"} & data.keys():
            raise ValueError("监测请选择常用或临时检测条件。")
        selected = self.store.latest_profile()
        common_environment = self.store.environment()
        profile, environment = self.prepare_conditions(data)
        preferences = read_preferences(self.store)
        options = monitor_defaults(preferences, {**data, "ingress": profile["run_ingress"]})
        reference = {"selected_profile_id": selected["id"] if selected else None, "environment": common_environment}
        return self.monitor.start({**profile, "condition_reference": reference}, environment, options)

    def open_data_folder(self, area):
        if area not in ("root", "backups") or os.name != "nt":
            raise ValueError("无法打开此本地目录。")
        path = self.store.root if area == "root" else self.store.root / "backups"
        if not path.is_dir() or path.resolve() != path:
            raise LookupError("目录尚不存在或链接目标不在便携目录内。")
        os.startfile(str(path))

    def profile(self, identifier, *, require_active=False):
        if identifier is None:
            profile = self.store.latest_profile()
        else:
            if not isinstance(identifier, str) or len(identifier) > 160:
                raise ValueError("档案标识无效。")
            profile = self.store.profile(identifier, active_only=require_active)
        if profile is None:
            raise ValueError("请先选择启用的档案。" if require_active else "档案不存在。")
        return profile

    def save_profile(self, payload):
        operation = payload.get("operation")
        if operation not in {"create", "edit", "copy"}:
            raise ValueError("档案保存操作无效。")
        if operation != "create" and not payload.get("profile_id"):
            raise ValueError("请选择要编辑或复制的档案。")
        previous = self.profile(payload.get("profile_id")) if operation != "create" else None
        if previous and payload.get("expected_revision") != previous["revision"]:
            raise ValueError("档案有其他修改，请重新打开预览。")
        original = dict(previous["settings"]) if previous else fresh_settings()
        config = original
        if choice := payload.get("vps_source"):
            config = change_vps(original, self.profile(choice)["settings"] if choice != "new" else None)
        updates = payload.get("settings", {})
        if not isinstance(updates, dict):
            raise ValueError("档案字段格式无效。")
        if operation == "copy" and config.get("entry_allowed") and not payload.get("confirm_entry") is True:
            updates = {**updates, "entry_allowed": False}
        if updates.get("entry_allowed") is True and config.get("entry_allowed") is not True:
            require_flag(payload, "confirm_entry", "请明确确认此入口的探测授权。")
        changed = apply_fields(config, updates)
        if changed.get("entry_allowed") and any(changed.get(field) != original.get(field)
                                                for field in ("protocol", "entry", "entry_port")):
            require_flag(payload, "confirm_entry", "请重新确认更换后入口的探测授权。")
        changed = node_snapshot(changed, original)
        saved = self.store.save_profile(changed, previous if operation == "edit" else None,
                                        select=operation == "create")
        return public_profile(saved)

    def conditions(self, selected, environment, profiles, default):
        preferences = self.store.condition_ingresses()
        methods = {profile["id"]: common_ingress(profile["settings"], preferences.get(profile["id"]), default)
                   for profile in profiles}
        common = None
        if selected:
            method = common_ingress(selected["settings"], preferences.get(selected["id"]), default)
            common = {**condition_snapshot(selected, environment, method["ingress"]), **method,
                      "token": condition_token(selected, method["ingress"], environment)}
        return {"default_ingress": default, "common": common, "profiles": methods}

    def save_conditions(self, payload):
        require_flag(payload, "confirmed", "请在代理客户端确认实际线路、入口与 TUN 后保存常用条件。")
        if not payload.get("profile_id"):
            raise ValueError("请选择要设为常用的线路。")
        profile = self.profile(payload["profile_id"], require_active=True)
        if payload.get("expected_revision") != profile["revision"]:
            raise ValueError("档案已变化，请重新选择。")
        preference = payload.get("ingress")
        if not isinstance(preference, str) or preference not in INGRESS_PREFERENCES:
            raise ValueError("请选择跟随程序默认、SOCKS5 或 HTTP CONNECT。")
        environment = self.store.save_conditions(profile, preference,
                                                 make_environment(self.store, payload.get("environment"), once=True))
        default = read_preferences(self.store)["quick"]["ingress"]
        return {"conditions": self.conditions(profile, environment, self.store.profiles(), default),
                "selected_profile_id": profile["id"], "environment": environment}

    def prepare_conditions(self, payload):
        selected = self.store.latest_profile()
        requested = self.profile(payload.get("profile_id"), require_active=True)
        expected = payload.get("expected_revision")
        if expected is not None and expected != requested["revision"]:
            raise ValueError("档案已变化，请重新预览检测条件。")
        if (not selected or selected["id"] != requested["id"] or payload.get("settings")
                or expected is not None and (payload.get("ingress") is not None or payload.get("environment") is not None)):
            require_flag(payload, "confirmed", "请在代理客户端切换线路或应用参数后确认。")
        environment = (make_environment(self.store, payload["environment"], once=True)
                       if payload.get("environment") is not None else self.store.environment())
        default = read_preferences(self.store)["quick"]["ingress"]
        ingress = current_ingress(self.store, requested, default, payload.get("ingress"))
        if "condition_token" in payload:
            token = payload["condition_token"]
            if ({"profile_id", "expected_revision", "environment", "ingress", "settings"} & payload.keys()
                    or token != condition_token(requested, ingress, environment)):
                raise ValueError("常用检测条件已变化，请重新确认。")
        return {**requested, "run_ingress": ingress}, environment

    def prepare_quick(self, payload):
        if "repeat_run_id" in payload:
            if {"profile_id", "expected_revision", "environment", "ingress", "settings", "condition_token"} & payload.keys():
                raise ValueError("历史复测使用保存快照，请勿混用当前或临时条件。")
            require_flag(payload, "confirmed", "请在代理客户端恢复上次实际条件后确认复测。")
            return self.store.prepare_repeat(payload["repeat_run_id"])
        requested, environment = self.prepare_conditions(payload)
        if payload.get("settings"):
            if payload.get("expected_revision") != requested["revision"]:
                raise ValueError("档案已变化，请重新预览参数。")
            permitted = {"hy2_up_mbps", "hy2_down_mbps", "hy2_congestion", "transport_tag", "variant_note"}
            if not isinstance(payload["settings"], dict) or payload["settings"].keys() - permitted:
                raise ValueError("临时测试仅接受客户端参数声明。")
            config = apply_fields(requested["settings"], payload["settings"])
            if config != requested["settings"]:
                requested = {**requested, "settings": config, "template_revision": requested["revision"]}
        return {**requested, "accepted_profile_id": requested["id"]}, environment

    def start_quick(self, payload):
        profile, environment = self.prepare_quick(payload)
        source = ("history" if profile.get("repeat_run_id") else "temporary"
                  if {"profile_id", "ingress", "environment", "settings"} & payload.keys() else "common")
        conditions = {**condition_snapshot(profile, environment, profile["run_ingress"]), "source": source}

        def perform(show, cancel):
            result = self.run(self.store, profile, show, concise=True, environment=environment, cancel=cancel)
            return {"status": result.status, "run_id": result.run_id, "message": result.error}

        return self.jobs.start("quick", perform, conditions=conditions)

    def history(self, arguments, *, max_items=30):
        query = {}
        for key in ("profile", "device", "line", "node", "protocol", "status", "revision", "network"):
            if arguments.get(key):
                query[key] = arguments[key][:160]
        if arguments.get("ingress"):
            query["ingress"] = resolve_ingress({}, arguments["ingress"])
        if arguments.get("environment"):
            if arguments["environment"] not in TUN:
                raise ValueError("TUN 筛选无效。")
            query["tun"] = arguments["environment"]
        for label, key, add in (("from", "on_or_after", 0), ("to", "before", 1)):
            if arguments.get(label):
                day = date.fromisoformat(arguments[label]) + timedelta(days=add)
                query[key] = datetime.combine(day, time.min).astimezone(timezone.utc).isoformat(timespec="milliseconds")
        offset = int(arguments.get("offset") or 0)
        if not 0 <= offset <= 100_000:
            raise ValueError("历史分页范围无效。")
        items = self.store.history(query, limit=max_items + 1, offset=offset)
        return {"runs": [self.run_card(item) for item in items[:max_items]], "more": len(items) > max_items}

    def run_card(self, run):
        sample = download_sample(self.store.samples(run["id"]))
        return {"id": run["id"], "start_utc": run["start_utc"], "status": run["status"],
                "revision": run["revision"], "settings": public_profile({"settings": run["settings"]})["settings"],
                "entry_method": recorded_ingress(run["details"]),
                "details": {"environment": effective_environment(run), "entry_method": recorded_ingress(run["details"])},
                "download": public_sample(sample) if sample else {},
                "report_available": self.store.report_file(run["report"]) is not None}

    def run_details(self, identifier):
        run = self.store.details(identifier)
        if not run:
            raise LookupError("找不到这次运行。")
        samples = self.store.samples(identifier)
        reference = read_analysis(self.store, run, samples)
        details = {**run["details"], "diagnostic": reference}
        gateway = details.get("gateway_selection")
        if gateway:
            gateway = {**gateway, "reason_label": gateway_reason_text(gateway.get("reason")),
                       "candidates": [{**candidate, "reason_label": gateway_reason_text(candidate.get("reason"))}
                                      for candidate in gateway.get("candidates", [])]}
        usage = details.get("interface_usage") or {}
        interfaces = [{"name": row.get("name"), "scope": row.get("scope"), "rx": row.get("rx"), "tx": row.get("tx"),
                       "rx_mbps": row.get("rx_mbps"), "tx_mbps": row.get("tx_mbps"), "reason": row.get("reason")}
                      for row in usage.get("rows", [])]
        basis = {key: reference[key] for key in ("mode", "historical", "retention_percent", "minimum_samples",
                                                "confidence", "current_reason", "current_missing_fields", "app_mbps")}
        basis["current_reason_label"] = REASON[reference["current_reason"]]
        basis["reference_samples"] = [{**{key: row[key] for key in (
            "start_utc", "reason", "included", "missing_fields", "different_fields", "entry_method", "mbps")},
            "reason_label": REASON[row["reason"]]}
                                      for row in reference["reference_samples"]]
        replay = replay_profile(run)
        reason = self.store.repeat_reason(run)
        repeat = {"available": reason is None, "reason": reason,
                  "snapshot": condition_snapshot(replay, replay_environment(run), replay["run_ingress"])}
        return {"run": self.run_card(run), "samples": [public_sample(row) for row in samples],
                "reference": basis, "gateway_selection": gateway,
                "interface_usage": {"status": usage.get("status"), "seconds": usage.get("seconds"), "rows": interfaces},
                "socks_owners": [pid for pid in details.get("socks_owners", []) if type(pid) is int],
                "summary": quick_summary(run, details, samples, run["status"], started=run["start_utc"]), "repeat": repeat}

    def state(self):
        latest = self.store.latest_profile()
        profiles = self.store.profiles()
        preferences = read_preferences(self.store)
        environment = self.store.environment()
        recent = self.store.history(limit=1)
        low, high = self.store.reference_thresholds() or THRESHOLDS
        return {"version": self.version, "profiles": [public_profile(item) for item in profiles],
                "selected_profile_id": latest["id"] if latest else None, "environment": environment,
                "conditions": self.conditions(latest, environment, profiles, preferences["quick"]["ingress"]),
                "networks": self.store.networks(), "job": self.jobs.view(),
                "latest_run": self.run_card(recent[0]) if recent else None,
                "fields": fields_catalog(), "ingress_options": INGRESS, "thresholds": {"severe": low, "degraded": high},
                "protocols": {key: protocol.name for key, protocol in PROTOCOLS.items()},
                "transports": {key: list(protocol.transports) for key, protocol in PROTOCOLS.items()},
                "preferences": preferences, "runtime": self.runtime_state(),
                "storage": {"root": str(self.store.root), "database_bytes": self.store.db.stat().st_size,
                            "can_open": os.name == "nt", "has_backups": (self.store.root / "backups").is_dir()},
                "monitor_available": True}

    def preview_delete(self, identifier):
        item = self.profile(identifier)
        with closing(self.store.connect()) as connection:
            plan = deletion_plan(self.store, connection, item["id"])
        return plan, {"name": item["settings"]["name"], "runs": len(plan[1]),
                      "reports": sum(bool(row[1]) for row in plan[1]),
                      "exclusive_reports": len(plan[2]), "bytes": sum(row["size"] for row in plan[2].values())}

    def delete(self, identifier, plan, *, permanent=False, backup_first=False):
        archive = create_backup(self.store.root, self.store.db) if backup_first else None
        pending = remove_profile(self.store, identifier, plan, permanent=permanent)
        return {"pending": pending, "backup": archive.name if archive else None}

    def backup_files(self):
        root = self.store.root / "backups"
        if not root.resolve().is_relative_to(self.store.root):
            raise ValueError("备份目录超出便携目录。")
        return sorted((p for p in root.glob("*.zip") if p.is_file() and not p.is_symlink()),
                      key=lambda p: p.stat().st_mtime, reverse=True)

    def restore(self, payload):
        require_flag(payload, "confirmed", "请确认恢复到独立目录。")
        source = next((file for file in self.backup_files() if file.name == payload.get("name")), None)
        target = payload.get("folder")
        if source is None or not isinstance(target, str) or not re.fullmatch(r"[\w -]{1,80}", target) or not target.strip():
            raise ValueError("请选择备份，并填写新目录名称（可用中文、空格、数字和连字符）。")
        return restore_backup(source, self.store.root.with_name(target.strip()))

    def export(self, identifier):
        record = self.store.details(identifier)
        if not record:
            raise LookupError("找不到这次运行。")
        samples = self.store.samples(identifier)
        return export_run(self.store.root, record, samples, read_analysis(self.store, record, samples), self.version)

    def start_check(self):
        def perform(show, _):
            show("正在读取本机系统计数。")
            with FileLease(self.store.root, "active-probe"):
                path, successful = local_check(self.store.root)
            return {"status": "complete", "message": f"10 次原生网卡读取中 {successful} 次有效。记录 {path.name}"}
        return self.jobs.start("self-check", perform)

    def compact(self):
        with (FileLease(self.store.root, "quick"), FileLease(self.store.root, "active-probe"),
              self.monitor.gate):
            if self.active_monitor() or self.active_job():
                raise Busy("请等监测、快测或本地任务结束后再整理。")
            return compact_database(self.store, details=True)
