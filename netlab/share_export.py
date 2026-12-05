"""Create a one-run share ZIP from explicit fields, never from private files."""
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from diagnostics import value
from https_probe import ALL_STAGE_LABELS
from report import GATEWAY_REASONS, STATUSES, TARGETS
from run_context import INGRESS, effective_environment, recorded_ingress


PROTOCOLS = {"hysteria2", "vless", "anytls", "other"}
SCOPES = {"physical", "virtual", "loopback"}
METHODS = {"HTTPS / SOCKS5h", "HTTPS / SOCKS5h / stdlib", "TCP", "ICMP", "ICMP / IcmpSendEcho",
           "local TCP", "HTTPS / HTTP CONNECT / stdlib"}
CATEGORIES = {"declared", "verified", "raw"}
REASONS = {"included", "user_excluded", "run_incomplete", "sample_incomplete", "conditions_unknown",
           "conditions_differ", "current_conditions_unknown"}
METRICS = ("actual_bytes", "expected_bytes", "total_s", "wall_s", "ttfb_s", "mbps", "rtt_ms")
OWN_METRICS = ("app_mbps", "ttfb_s", "nominal_down_mbps", "nominal_percent", "retention_percent")
HISTORY_METRICS = ("count", "min_mbps", "max_mbps", "median_mbps", "ttfb_median_s", "first_mbps",
                   "high_anchor_mbps")


def allowed(key, keys):
    return key if isinstance(key, str) and key in keys else "unknown"


def code(raw, upper):
    return raw if type(raw) is int and 0 <= raw <= upper else None


def as_json(data):
    return (json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")


def share_sample(sample, index):
    return {
        "sample": f"S{index}", "run": "R1", "target": allowed(sample.get("target"), TARGETS),
        "status": allowed(sample.get("status"), STATUSES), "method": allowed(sample.get("method"), METHODS),
        "family": allowed(sample.get("family"), {"IPv4", "IPv6"}), "direction": allowed(sample.get("direction"), {"download", "upload"}),
        "http": code(sample.get("http"), 599), "icmp_code": code(sample.get("icmp_code"), 65535),
        "failure_stage": allowed(sample.get("failure_stage"), ALL_STAGE_LABELS),
        "entry_method": allowed(sample.get("entry_method"), INGRESS),
        **{key: value(sample.get(key)) for key in METRICS},
    }


def diagnostic_payload(analysis):
    rows = []
    for index, row in enumerate(analysis["reference_samples"], 1):
        rows.append({
            "reference": f"H{index}", "compared_with": "R1",
            "included": row.get("included") is True, "reason": allowed(row.get("reason"), REASONS),
            **{key: value(row.get(key)) for key in ("actual_bytes", "total_s", "mbps", "ttfb_s")},
        })
    return {
        "mode": allowed(analysis.get("mode"), CATEGORIES), "minimum_samples": code(analysis.get("minimum_samples"), 100),
        "grade": allowed(analysis.get("grade"), {"establishing", "severe", "degraded", "within"}),
        "path_verified": analysis.get("path_verified") is True,
        "confidence": allowed(analysis.get("confidence"), {"low", "medium"}),
        "thresholds_percent": [value(raw) for raw in analysis["thresholds"]],
        **{key: value(analysis.get(key)) for key in OWN_METRICS},
        "historical": {key: value(analysis["historical"].get(key)) for key in HISTORY_METRICS},
        "reference_samples": rows,
    }


def runtime_evidence(run):
    details = run["details"]
    usage = details.get("interface_usage") or {}
    interfaces = []
    for index, row in enumerate(usage.get("rows", []), 1):
        interfaces.append({"interface": f"I{index}", "scope": allowed(row.get("scope"), SCOPES),
                           "rx_bytes": value(row.get("rx")), "tx_bytes": value(row.get("tx")),
                           "rx_mbps": value(row.get("rx_mbps")), "tx_mbps": value(row.get("tx_mbps"))})
    queries = []
    for row in details.get("windows_queries", []):
        queries.append({"query": allowed(row.get("query"), {"counters", "gateways", "owners"}),
                        "phase": allowed(row.get("phase"), {"start", "end", "metadata"}),
                        "status": allowed(row.get("status"), STATUSES),
                        "seconds": value(row.get("seconds")), "system_code": code(row.get("system_code"), 65535)})
    gateway = details.get("gateway_selection") or {}
    return {
        "run": "R1", "status": allowed(run.get("status"), STATUSES),
        "gateway_choice": {
            "status": allowed(gateway.get("status"), {"selected", "unknown", "not_found", "not_applicable", "unavailable"}),
            "reason": allowed(gateway.get("reason"), GATEWAY_REASONS),
        },
        "entry_method": recorded_ingress(details),
        "protocol_declared": allowed(run["settings"].get("protocol"), PROTOCOLS),
        "tun_declared": allowed(effective_environment(run).get("tun"), {"on", "off"}),
        "runtime_seconds": value(details.get("elapsed_seconds")), "application_bytes": value(details.get("application_bytes")),
        "budget_bytes": value(details.get("budget_bytes")), "interface_window_s": value(usage.get("seconds")),
        "interface_status": allowed(usage.get("status"), STATUSES), "interfaces": interfaces, "queries": queries,
    }


def export_run(root, run, samples, analysis, version):
    root = Path(root).resolve()
    folder = root / "exports"
    if not folder.resolve().is_relative_to(root):
        raise ValueError("脱敏输出目录超出便携目录。")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"netlab-share-{uuid4().hex[:12]}.zip"
    sample_rows = [share_sample(sample, index) for index, sample in enumerate(samples, 1)]
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, share_sample({}, 0).keys(), lineterminator="\n")
    writer.writeheader()
    writer.writerows(sample_rows)
    files = {
        "run.json": as_json({"run": "R1", "samples": sample_rows, "stages": [
            {"sample": f"S{index}", "stage": stage["key"], "status": allowed(stage.get("status"), STATUSES),
             "elapsed_ms": value(stage.get("elapsed_ms")), "code": code(stage.get("code"), 65535)}
            for index, sample in enumerate(samples, 1) for stage in sample.get("stages", [])
            if stage.get("key") in ALL_STAGE_LABELS
        ]}),
        "samples.csv": stream.getvalue().encode("utf-8-sig"),
        "diagnostics.json": as_json(diagnostic_payload(analysis)),
        "local-evidence.json": as_json(runtime_evidence(run)),
    }
    version = version if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z]+\.[0-9]+)?", version) else "unknown"
    manifest = {"format": 1, "kind": "netlab_redacted_share", "tool_version": version,
                "sha256": {name: sha256(data).hexdigest() for name, data in files.items()},
                "measurement": {"mbps": "application_bytes * 8 / wall_seconds / 1000000",
                                "nominal_percent": "app_mbps * 100 / nominal_down_mbps",
                                "retention_percent": "app_mbps * 100 / historical.median_mbps",
                                "interface": "independent window; do not sum interfaces",
                                "unknown": "JSON null or unknown, CSV empty for missing numbers"}}
    with TemporaryDirectory(prefix=".share-", dir=folder) as temp:
        staging = Path(temp) / "share.zip"
        with ZipFile(staging, "w", compression=ZIP_DEFLATED) as archive:
            for name, data in files.items():
                archive.writestr(name, data)
            archive.writestr("manifest.json", as_json(manifest))
        with ZipFile(staging) as archive:
            if archive.testzip():
                raise ValueError("脱敏包校验失败。")
        staging.rename(target)
    return target
