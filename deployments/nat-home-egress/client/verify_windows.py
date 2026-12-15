"""A single guided check. Only explicit loopback SOCKS with remote hostname handling."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import ipaddress
import subprocess
import sys

from modes import Refused, digest, one, read_gui, require, validate_node
from sync import DEFAULT, checked, current, file_json


def request(port, url, limit=None, partial=False):
    cmd = ["curl.exe", "-q", "--noproxy", "", "--socks5-hostname", "127.0.0.1:" + str(port),
           "--retry", "0", "--max-time", "10" if partial else "45", "-sS", "--proto", "=https"]
    if limit:
        cmd += ["--max-filesize", str(limit), "-o", "NUL", "-w",
                "%{http_code} %{size_download} %{time_total} %{speed_download}"]
        if partial:
            cmd += ["--range", "0-999999"]
    else:
        cmd += ["--fail", "--max-filesize", "256"]
    r = subprocess.run(cmd + [url], capture_output=True, timeout=51)
    if limit:
        result = r.stdout.decode("ascii").split()
        require(len(result) == 4 and all(word.replace(".", "").isdigit() for word in result), "curl 输出格式不符")
        print("状态、字节、秒、B/s", *result, "退出码", r.returncode)
        return
    require(r.returncode == 0, "出口查询失败，核实本地端口和规则")
    return ipaddress.IPv4Address(r.stdout.decode().strip())


def main():
    prefs = file_json(DEFAULT / "settings.json")
    root = Path(prefs["root"])
    live = root / "binConfigs" / "config.json"
    bundles = DEFAULT / "releases"
    active = current(bundles)["active"]
    manifest = checked(bundles, active, Path(prefs["core"]))
    _, profiles = read_gui(root / "guiConfigs" / "guiNDB.db", prefs["rules"], prefs["names"])
    port = int(input("请输入主窗口显示的本地 mixed 端口 "))
    require(1 <= port <= 65535, "端口不符")
    print("先使用没有分流这两个测试域名的原固定线路规则。保持 TUN、系统代理和防护。")
    print("每次选择后等核心就绪。结果仅在内存中对照，核对客户端出站日志。")
    reference = {}

    def select(label):
        input("切换至 " + label + " 后按回车 ")
        data = file_json(live)
        require(any(i.get("port") == port and i.get("protocol") in ("socks", "mixed")
                    for i in data["inbounds"]), "mixed 端口与当前配置不符")
        return data

    for role in ("lc-vl", "home-vl", "home-hy", "lc-hy"):
        data = select(profiles[role]["Remarks"])
        node = one((o for o in data["outbounds"] if o["tag"] == "proxy"), "找不到主出站")
        validate_node(node, profiles[role], role)
        ip = request(port, "https://api.ipify.org")
        group = role.split("-")[0]
        require(ip == reference.setdefault(group, ip), "同一组的实测 IPv4 有变化，请查出站或动态地址")
        if len(reference) == 2:
            require(reference["home"] != reference["lc"], "两出口相同，请先核实测试规则和命中出站")
        print(role, "固定节点及本次 IPv4 对照一致")
        if group == "home":
            for n in (1000000, 5000000):
                request(port, "https://speed.cloudflare.com/__down?bytes=" + str(n), n)
            request(port, "https://cachefly.cachefly.net/50mb.test", 1000000, True)
        require(digest(file_json(live)) == digest(data), "验证期间配置发生变化")
    for mode in ("HY2", "VLESS", "HY2-hop"):
        if mode not in manifest["files"]:
            continue
        data = select("智能 " + mode)
        require(digest(data) == manifest["files"][mode], "导入副本与发布版不符，先核对配置与重载")
        with ThreadPoolExecutor(max_workers=2) as pool:
            lc = pool.submit(request, port, "https://ipv4.icanhazip.com/")
            home = pool.submit(request, port, "https://api.ipify.org")
            require(lc.result() == reference["lc"] and home.result() == reference["home"], "双出口实测不符")
        require(digest(file_json(live)) == digest(data), "验证期间配置发生变化")
        print(mode, "配置和并行 IPv4 出口通过")
    print("还需核对实际出站日志、跳跃目的端口、DNS、IPv6 与切换期间无泄漏。")


if __name__ == "__main__":
    try:
        main()
    except Refused as exc:
        sys.exit("停止。 " + str(exc))
    except Exception as exc:
        sys.exit("停止。 " + type(exc).__name__)
