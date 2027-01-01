"""Offline checks for a completed lab directory. Does not open a client, process or socket."""

from collections import Counter
import json
from pathlib import Path
import sys

ORD = "SOCKS-ordinary"
TAG = "SOCKS-mixed-tag-tun"
STOCK = "WPF-ordinary-SOCKS"
NONE = "no-proxy"
FIELD_NAMES = {"adapters", "ipInterfaces", "addresses", "routes", "dns", "proxy", "firewallProfiles", "services"}
LABELS = {
    "specified-a": "A",
    "specified-b": "B",
    "specified-c": "C",
    "specified-d": "D",
    "other-sni": "A",
    "sni-denied": "block",
    "only-http-host": "B",
    "no-visible-domain": "A",
    "v6-numeric": "B",
    "direct-control": "direct",
    "udp443-denied": "block",
    "h3-no-proxy": "bypass",
    "h3-sniff-off": "A",
    "h3-visible-name": "B",
    "quic-initial-denied": "block",
    "quic-initial-lab-port": "B",
    "ordinary-still-active": "B",
    "no-proxy-during-listener": "bypass",
    "no-proxy-v6-loopback": "bypass-v6",
    "no-proxy-before": "bypass",
    "no-proxy-after": "bypass",
    "no-proxy-v6-before": "bypass-v6",
    "no-proxy-v6-after": "bypass-v6",
    "prior-stream-after-client-stop": "closed",
    "new-stream-after-swap": "A",
    "visible-not-read": "A",
    "upstream-down": "unavailable",
    "other-exit-remains": "A",
    "application-resolved-ip": "B",
    "resolved-ip-no-name": "A",
}
VIEWS = [
    "worker-before",
    "three-imported",
    "stock-VLESS",
    "stock-forced-exit-VLESS",
    "stock-HY2",
    "simulated-permission-denied",
    "workbench-normal-close",
    "stock-forced-exit-HY2",
    "ordinary-servers-stopped",
    "stock-reload-bind-failed",
    "stock-reload-conflict-released",
    "core-init-rejected",
    "core-replacement-port-conflict",
    "core-abrupt-exit",
    "VLESS-ordinary",
    "VLESS-mixed-with-tun-tag",
    "VLESS-new-after-swap",
    "HY2-ordinary",
    "HY2-mixed-with-tun-tag",
    "matrix-stopped",
    "stock-returned",
    "stock-final-exit",
    "worker-after",
]
SCOPE = ["supervisor-before", "supervisor-timeout-clean", "supervisor-after"]


def expected(stock, ipv6):
    target = Counter()

    def add(combo, via, *items):
        target.update((combo, via, case) for case in items)

    if not stock:
        add("control", NONE, "no-proxy-before", "no-proxy-after", "h3-no-proxy")
        if ipv6:
            add("control", NONE, "no-proxy-v6-before", "no-proxy-v6-after")
    for combo in ("VLESS", "HY2") if stock else ("VLESS", "HY2", "HY2-hop", "MULTI"):
        add(combo, NONE, "no-proxy-during-listener")
        if ipv6:
            add(combo, NONE, "no-proxy-v6-loopback")
        if stock:
            add(combo, STOCK, "specified-a", "specified-b", "other-sni", "sni-denied")
            if combo == "HY2":
                add(combo, STOCK, "ordinary-still-active")
            continue
        for via in (ORD, TAG):
            add(combo, via, "specified-a", "specified-b", "other-sni", "prior-stream-after-client-stop")
            if combo == "MULTI":
                add(combo, via, "specified-c", "specified-d")
            if combo in {"VLESS", "HY2"}:
                add(
                    combo,
                    via,
                    "sni-denied",
                    "only-http-host",
                    "no-visible-domain",
                    "v6-numeric",
                    "direct-control",
                    "udp443-denied",
                    "h3-visible-name",
                )
            if combo == "HY2":
                add(
                    combo,
                    via,
                    "dns-success",
                    "dns-failure",
                    "application-resolved-ip",
                    "resolved-ip-no-name",
                    "quic-initial-denied",
                    "quic-initial-lab-port",
                )
        if combo in {"VLESS", "HY2"}:
            add(combo + "-upstream-down", TAG, "upstream-down", "other-exit-remains")
    if not stock:
        add("VLESS-swapped", TAG, "new-stream-after-swap")
        add("VLESS-sniff-off", TAG, "visible-not-read", "h3-sniff-off")
        for _ in range(2):
            add("HY2-hop", TAG, "existing-stream-after-hop", "new-stream-across-hop")
    return target


def audit_rows(rows, stock, ipv6):
    index = {}
    seen = Counter()
    for n, row in enumerate(rows, 1):
        key = row["id"]
        assert key == ("lab-wpf-" if stock else "lab-") + f"{n:04d}" and key not in index
        combo, via, case = row["combination"], row["entry"], row["case"]
        if case != "keep-stream-active":
            seen[combo, via, case] += 1
        assert row["family"] == (6 if "v6" in case else 4)
        want = LABELS.get(case)
        signal = row["evidence"]
        is_dns = case in {"dns-success", "dns-failure"}
        if is_dns:
            want = "A" if via == TAG else "direct"
            assert row["rcode"] == (0 if case == "dns-success" else 3)
            assert row["query_id"] == 999 + n and signal == "question-and-reply-id"
        if is_dns or case in {"application-resolved-ip", "resolved-ip-no-name"}:
            assert row["dns"] == ("tag-53/A" if via == TAG else "app-local/direct")
        else:
            assert row["dns"] == "literal-address"
        if "stream" in row:
            source = index[row["stream"]]
            assert source["combination"] == combo and source["entry"] == via
            assert source["case"] in ("specified-a", "specified-b")
            if case == "prior-stream-after-client-stop":
                assert source["received"] == "B" and signal == "EOF-or-reset"
            else:
                assert (
                    combo == "HY2-hop"
                    and via == TAG
                    and case in ("keep-stream-active", "existing-stream-after-hop")
                )
                want = source["received"]
                assert signal == "same-tls-receiver-id-and-response"
                if case == "existing-stream-after-hop":
                    assert min(row["distinct_destination_ports"], row["distinct_source_ports"]) > 1
        elif case == "new-stream-across-hop":
            want = row["expected"]
            assert want in {"A", "B"}
        assert want and row["expected"] == want
        if want in ("block", "unavailable", "closed"):
            assert row["received"] == "none"
            if want != "closed":
                assert signal.endswith("+no-receipt") or signal == "no-datagram"
        else:
            assert row["received"] == want
            if case.startswith("h3-"):
                assert row["traffic"] == "http3" and row["status"] == 200 and row["hostname_verified"] is True
                assert row["alpn"] == "h3" and row["quic_version"] == 1 and len(row["datagrams"]) == 2
                assert min(row["datagrams"]) > 0 and signal == "h3-both-handshakes-and-id"
            elif not is_dns and "stream" not in row:
                assert signal == (
                    "exact-payload" if case == "quic-initial-lab-port" else "receiver-id-and-response"
                )
        if via in (ORD, TAG) and not is_dns and "stream" not in row:
            fallback = case in (
                "h3-sniff-off",
                "visible-not-read",
                "other-sni",
                "no-visible-domain",
                "resolved-ip-no-name",
            )
            assert row["core_out"] == ("B" if want == "unavailable" else want)
            assert row["core_match"] == (">>" if fallback else "->")
            assert row["decision"] == ("default" if fallback else "rule")
        else:
            assert "core_match" not in row and "core_out" not in row
        if via == NONE:
            assert row["decision"] == "no-proxy" and want.startswith("bypass")
        if via == STOCK:
            assert row["decision"] == "receiver-only"
        index[key] = row
    assert seen == expected(stock, ipv6)
    if not stock:
        for name in ("existing-stream-after-hop", "new-stream-across-hop"):
            assert sorted(r["received"] for r in rows if r["case"] == name) == ["A", "B"]


def audit(folder):
    if not __debug__:
        raise RuntimeError("audit requires assertions")

    def read(filename):
        return json.loads((folder / filename).read_bytes())

    controls = read("controls.json")
    assert controls["trial_sha256"] == "4f0a46930eae55e7961be8f87b0bb36f0c39f257ec5ff192038b320524438986"
    assert (
        controls["device"] == "none"
        and controls["adapter_test"] == "not-run"
        and not controls["wpf_tun_selected"]
    )
    assert controls["timeout_probe"] == "own-child-listener-released" and controls["ppm"] == "deferred"
    assert controls["protocol"] == "26.10.10" and controls["quic"] == "Initial + H3 GET with qh3 2.1.2"
    prefixes = controls["simulated_prefixes"]
    assert len(prefixes) == 9 and {p["case"] for p in prefixes if p["accepted"]} == {
        "both-default",
        "split-both",
        "ipv4-only-unrequested",
    }
    assert {p["case"] for p in prefixes if not p["accepted"]} == {
        "ipv4-partial",
        "ipv6-partial",
        "ipv6-partial-unrequested",
        "ipv6-missing-with-address",
        "ipv6-missing-requested",
        "unrecognized",
    }
    core = controls["core"]
    assert core["invalid_start_exit"] and core["conflicting_start_exit"] and core["prior_socks_replied"]
    assert core["isolated_process_stop"] == "listener-closed"
    rows = read("receipts.json")
    ipv6 = controls["ipv6"] == "direct-loopback-plus-SOCKS-metadata"
    audit_rows(rows, False, ipv6)
    windows = controls["windows"]
    assert controls["core_sha256"] == (
        "accbc95197799903338d59796dff54f79e854cea6cfc87be9c9949211f9a96e6"
        if windows
        else "4cca4de3ab8c16b3803a70e9ebe0570d2a72480c716d89aa91603ec568bf0f44"
    )
    views = controls["views"]
    outer = controls["supervisor"]
    ordinary = []
    if windows:
        assert controls["wpf"] == "7.25.6"
        assert [v["stage"] for v in controls["availability"]] == ["seed", "VLESS", "HY2"]
        for v in controls["availability"]:
            assert v["local"] >= 0 and v["proxied"] >= 0 and 0 <= v["client_hellos"] <= v["local"] + v["proxied"]
        ordinary = read("ordinary.json")
        audit_rows(ordinary, True, ipv6)
        assert [v["case"] for v in views] == VIEWS and [v["case"] for v in outer] == SCOPE
        for v in views + outer:
            assert set(v["unchanged"]) == FIELD_NAMES and all(x is True for x in v["unchanged"].values())
            assert v["deviceCount"] == v["companion"] == 0
            assert v["activeInterfaces"] and v["route4"]
            assert "compare" not in v
        for i, v in enumerate(views[1:-1], 1):
            assert v["ordinary_unchanged"] == 3 and v["bindings_unchanged"] == (3 if i < 6 else 4)
            assert v["routing_unchanged"] and v["source_rows_unchanged"] == 6 and v["gui_tun"] is False
            assert v["selection"] in ("seed", "VLESS", "HY2")
            if v["case"] in (
                "stock-VLESS",
                "stock-HY2",
                "workbench-normal-close",
                "stock-returned",
                "simulated-permission-denied",
            ):
                assert v["runtime"] == "ordinary-copy-and-owner-match" and v["gui"] == 1
            if v["case"] == "stock-reload-bind-failed":
                assert v["gui"] == 1 and v["xray"] == 0 and "runtime" not in v
        closing = [views[0], views[-1], *outer]
        assert all(v["gui"] == v["xray"] == 0 for v in closing)
    else:
        assert not (views or outer or controls["wpf"]) and not (folder / "ordinary.json").exists()
    print(
        "audit28",
        len(rows),
        "matrix events,",
        len(ordinary),
        "WPF ordinary events,",
        len(views) + len(outer),
        "Windows views",
    )
    return rows, ordinary, controls


if __name__ == "__main__":
    audit(Path(sys.argv[1]))
