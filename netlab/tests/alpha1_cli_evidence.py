"""Drive the real CLI with a synthetic CS profile and no network activity."""
import argparse
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from data_menu import backup_menu, history_menu
from environment_ui import edit_environment
from netlab import QuickResult
from profile_delete import delete_screen
from profile_ui import choose_profile, edit_profile
from session_ui import main_menu, run_session
from storage import Store
from terminal import Back, Terminal


START_TIME = "2026-12-03T20:29:46+08:00"


def fixture(store):
    profile = store.save_profile({
        "name": "CS 日常（合成）", "protocol": "hysteria2", "port": 10808, "proxy_mode": "mixed",
        "entry": "192.0.2.17", "entry_port": 443, "entry_allowed": False, "device_name": "CS 演示 VPS",
        "device_region": "演示地区", "device_role": "单跳代理", "node_name": "CS HY2 合成",
        "hy2_up_mbps": "auto", "hy2_down_mbps": 25, "variant_note": "终端渲染夹具",
        "nominal_down_mbps": 100, "nominal_up_mbps": 50,
    }, None)
    environment = store.save_environment({"network_name": "演示 Wi-Fi", "tun": "off"})
    run_id, _ = store.begin_run(profile["revision"], environment=environment)
    interface = {"id": "wifi", "index": 4, "name": "演示 WLAN", "rx_mbps": 7.12, "tx_mbps": .24,
                 "rx": 5_630_298, "tx": 189_789, "scope": "physical", "reason": None, "status": "ok"}
    details = {
        "local_time": START_TIME, "elapsed_seconds": 7.1, "mode": "explicit_socks", "environment": environment,
        "application_bytes": 4_049_216, "budget_bytes": 10_000_000,
        "interface_usage": {"seconds": 6.32, "rows": [interface]},
        "gateways": [{"id": "wifi", "index": 4}],
        "modules": {"https": "complete", "counters": "ok", "gateways": "ok", "owners": "ok"},
    }
    samples = [
        {"target": "socks_port", "status": "ok"},
        {"target": "gateway_icmp", "status": "ok", "rtt_ms": 9, "family": "IPv4"},
        {"target": "exit_trace", "status": "ok", "http": 200, "country": "HK", "family": "IPv6"},
        {"target": "https_small", "status": "ok", "http": 200, "ttfb_s": .274, "total_s": .298, "actual_bytes": 16384},
        {"target": "https_small_32k", "status": "ok", "http": 200, "ttfb_s": .311, "total_s": .397, "actual_bytes": 32768},
        {"target": "https_download", "status": "ok", "http": 200, "ttfb_s": .367, "total_s": 4.915,
         "actual_bytes": 4_000_000, "mbps": 6.51},
    ]
    for sample in samples:
        store.save_sample(run_id, sample)
    path = store.root / "reports" / "quick" / "2026-12-03" / f"202946-synth-{run_id}.html"
    path.parent.mkdir(parents=True)
    path.write_text("<!doctype html><meta charset=utf-8><title>合成报告</title>", encoding="utf-8")
    store.finish_run(run_id, "complete", details, path)
    return profile, QuickResult(run_id, "complete", path, details, samples)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("screen", choices=("main", "result", "profile", "profiles", "history", "environment",
                                           "backup", "delete", "error", "cancel"))
    parser.add_argument("--plain", action="store_true")
    parser.add_argument("--native-console", action="store_true")
    parser.add_argument("--classic-capture", type=Path)
    parser.add_argument("--keys", nargs="*", default=[])
    parser.add_argument("--size", nargs=2, type=int, default=(80, 25))
    args = parser.parse_args()
    source = None
    if args.native_console or args.classic_capture:
        from windows_classic_console import bind_console_streams
        bind_console_streams()
    if args.classic_capture:
        from windows_classic_console import RecordingInput
        source = RecordingInput(args.classic_capture, *args.size, args.keys)
    if args.native_console:
        actual = os.get_terminal_size(sys.stdout.fileno())
        if actual != tuple(args.size):
            raise RuntimeError(f"Expected console dimensions {tuple(args.size)}, received {actual}")
    ui = Terminal(source=source, plain=args.plain)
    with TemporaryDirectory(prefix="NetLab-alpha1-") as directory:
        store = Store(Path(directory) / "中文 合成数据")
        profile, result = fixture(store)

        def simulate(_store, _profile, show, **_options):
            show("第 1 步  检查本地网卡及代理入口")
            show("第 2 步  观察出口并请求 HTTPS 小对象")
            show("第 3 步  限量下载 4 MB（最多 12 秒）")
            if source is not None:
                source.snapshot()
            if args.screen == "error":
                return QuickResult(None, "failed", None, {}, [], "合成错误：当前无法写入数据。")
            if args.screen == "cancel":
                return QuickResult(result.run_id, "cancelled", None, result.details, result.samples[:2])
            return result

        operations = {
            "main": lambda: main_menu(store, ui, None),
            "profile": lambda: edit_profile(store, ui, profile),
            "profiles": lambda: choose_profile(store, ui),
            "history": lambda: history_menu(store, ui, lambda _: None),
            "environment": lambda: edit_environment(store, ui),
            "backup": lambda: backup_menu(store, ui),
            "delete": lambda: delete_screen(store, ui, profile),
        }
        try:
            if args.screen in operations:
                operations[args.screen]()
            else:
                run_session(store, ui, profile, simulate, lambda _: None)
        except Back:
            pass


if __name__ == "__main__":
    main()
