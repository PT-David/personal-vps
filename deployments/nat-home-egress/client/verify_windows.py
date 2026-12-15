"""Short-lived, explicit SOCKS tests. No permanent probes, traffic capture or direct retry."""
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from modes import TARGETS, clean_rule, digest, dynamic, generate, one, require
from sources import NO_WINDOW, live_path, snapshot, windows_query
from sync import DEFAULT, file_json, reason, release, settings


def request(port, domain):
    require(domain in TARGETS.values(), "只允许内置无登录验证站点")
    curl = Path(os.environ["SystemRoot"]) / "System32/curl.exe"
    cmd = [str(curl), "-q", "--noproxy", "", "--socks5-hostname", "127.0.0.1:" + str(port),
           "--retry", "0", "--max-time", "15", "-sS", "--proto", "=https", "--fail",
           "--max-filesize", "256", "https://" + domain + "/"]
    r = subprocess.run(cmd, capture_output=True, timeout=20, creationflags=NO_WINDOW)
    require(r.returncode == 0, "代理 HTTPS 请求失败，检查本机端口、出站日志和目标可用性")
    try:
        value = ipaddress.IPv4Address(r.stdout.decode("ascii").strip())
    except ValueError:
        raise ValueError("invalid_response") from None
    require(value.is_global, "未返回公网 IPv4")
    return value


def listener(root, port):
    require(os.name == "nt", "联网核对需要本机 Windows，未发起请求")
    answer = windows_query(
        "$p=Get-NetTCPConnection -LocalPort ([int]$env:P3_PORT) -State Listen | "
        "Where-Object {$_.LocalAddress -in @('127.0.0.1','0.0.0.0')} | "
        "Select-Object -ExpandProperty OwningProcess -Unique;"
        "if(@($p).Count -eq 1 -and (Get-Process -Id $p).Path -eq $env:P3_CORE){$p}",
        P3_PORT=str(port), P3_CORE=str(root / "bin" / "xray" / "xray.exe"))
    require(answer.isdecimal(), "无法确认本机端口属于所选 Xray，请核对核心及权限，不要关闭防护")
    return answer


def destinations(config, profiles=None):
    """Check both explicit rules before any request. General fallbacks are not proof."""
    tags = {"LC": "proxy", "HOME": "HOME"}
    if profiles:
        tags["HOME"] = dynamic(profiles["home-hy"])
    pending = set(TARGETS)
    for raw in config["routing"]["rules"]:
        r = clean_rule(raw)
        if not pending:
            break
        if r["outboundTag"] in {"block", "dns"} or r.get("process") and r["outboundTag"] == "direct":
            continue
        if r.get("inboundTag") and "socks" not in r["inboundTag"]:
            continue
        if r.get("network") == "udp":
            continue
        matched = [g for g in pending if r.get("domain") == ["full:" + TARGETS[g]]
                   and r.get("outboundTag") == tags[g]
                   and set(r) <= {"type", "outboundTag", "domain"}]
        require(matched, "请把两条精确验证规则移到其他分流规则前，保留必要阻断，再同步")
        pending.remove(matched[0])
    require(not pending, "缺少精确验证规则，请在向导生成并追加后同步")


class Verifier:
    """Keep the two reference IPs in this object only. The return value is safe to serialize."""
    def __init__(self, folder=DEFAULT):
        self.folder = folder
        self._reference = None

    def check(self):
        rows = [dict(target=domain, expected=g, observed="unknown", status="not_tested", reason=None)
                for g, domain in TARGETS.items()]
        report = dict(schema=1, mode=None, rules=None, status="error", reason=None, results=rows,
                      protocol_evidence="config_only", port_hopping="not_tested")
        try:
            folder, manifest = release(self.folder)
            report["rules"] = manifest["rules"][:12]
            prefs = settings(self.folder)
            root = Path(prefs["root"])
            path = live_path(root)
            data = file_json(path)
            signature = digest(data)
            native = signature == manifest["base"]
            if native:
                self._reference = None
                report["mode"] = "native"
                base, rules, profiles, defaults = snapshot(prefs)
                expected = generate(base, rules, profiles, prefs["code"], defaults)
                require(data == base and {k: digest(v) for k, v in expected.items()} == manifest["files"],
                        "原生主本或节点有变，请先重新同步")
                destinations(data, profiles)
            else:
                report["mode"] = one((k for k, v in manifest["files"].items() if v == signature),
                                     "运行文件与已发布三组合或原生基准不符，请核对导入版本")
                destinations(data)
                require(self._reference and self._reference[0] == folder and
                        time.monotonic() - self._reference[1] < 1800,
                        "请先同步并在普通固定 HY2 ＋ 主本下验证一次基准，半小时内保持工具打开")
            inbound = one((i for i in data["inbounds"] if i.get("tag") == "socks"
                           and i["protocol"] in ("socks", "mixed")), "找不到主 mixed 入站")
            port = inbound["port"]
            require(type(port) is int and 1 <= port <= 65535, "mixed 端口无效")
            owner = listener(root, port)
            require(signature == digest(file_json(path)), "运行文件已发生变化，请等待加载完成")
            answers = {}
            with ThreadPoolExecutor(max_workers=2) as pool:
                jobs = {r["target"]: pool.submit(request, port, r["target"]) for r in rows}
                for row in rows:
                    try:
                        answers[row["expected"]] = jobs[row["target"]].result()
                    except Exception as exc:
                        row.update(status="error", reason=reason(exc))
            require(owner == listener(root, port) and signature == digest(file_json(path))
                    and release(self.folder)[0] == folder, "验证期间核心或配置已改变，结果无效")
            if native:
                require(len(answers) == 2 and answers["LC"] != answers["HOME"],
                        "基准缺失或两出口相同。请核实出站日志和测试域名")
                self._reference = (folder, time.monotonic(), answers)
            for row in rows:
                key = row["expected"]
                if key in answers:
                    observed = next((g for g, ip in self._reference[2].items() if ip == answers[key]), "unknown")
                    success = observed == key
                    row.update(observed=observed, status="reference" if native else ("pass" if success else "mismatch"),
                               reason=None if success else "与原生出口不同，请检查动态地址和分流")
            require(all(r["status"] in ("reference", "pass") for r in rows), "有目标失败或与基准不符，未切换出口")
            report["status"] = "reference" if native else "pass"
        except Exception as exc:
            report["reason"] = reason(exc)
        return report


def main():
    verifier = Verifier()
    for i in range(4):
        if i:
            print("请选择下一组合并等待核心加载，按回车继续，输入 q 结束", file=sys.stderr)
            if sys.stdin.readline().strip().lower() == "q":
                return 0
        result = verifier.check()
        print(json.dumps(result), flush=True)
        if result["status"] == "error":
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
