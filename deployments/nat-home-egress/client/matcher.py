"""Pure explanation of business routes. No DNS, geodata, regex execution or runtime state."""

from dataclasses import dataclass
from ipaddress import ip_address, ip_network
from itertools import groupby
import re

import books
import editor
import egress
import policy
from common import Refused, require

_BAD = "请输入一个域名或单个 IPv4 / IPv6 地址。网段只用于规则，不能用单个地址代表整个网段。"


def _literal(value):
    # Xray 701af60 normalizes IPv4-mapped addresses on input and in ParseAddress.
    ip = ip_address(value)
    return ip.ipv4_mapped if ip.version == 6 and ip.ipv4_mapped else ip


def _target(value):
    require(isinstance(value, str), _BAD)
    value = value.strip()
    require(value and len(value) <= 254 and not any(c in value for c in "/%[]"), _BAD)
    try:
        return _literal(value)
    except ValueError:
        pass
    value = value.removesuffix(".").lower()
    require(
        not re.fullmatch(r"[0-9.]+", value)
        and len(value) <= 253
        and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in value.split(".")),
        _BAD + " 国际化域名请用 ASCII 编码。",
    )
    return value


def _domain(values, name, msg):
    found = ""
    missing = []
    for value in values:
        kind, sep, word = value.partition(":")
        if not sep:
            kind, word = "keyword", value
        require(word and word.strip() == word, msg + "域名条件为空或包含多余空格。")
        word = word.lower()
        if kind not in ("full", "domain", "keyword"):
            missing.append("地理域名库" if kind in ("geosite", "ext", "ext-domain") else "表达式或扩展条件")
            continue
        if not isinstance(name, str):
            continue
        if {
            "full": name == word,
            "domain": name == word or name.endswith("." + word),
            "keyword": word in name,
        }[kind]:
            found = found or value
    if not isinstance(name, str):
        return False, "目标为 IP，未提交域名"
    if found:
        return True, "域名 " + found
    if missing:
        return None, "需核对" + "、".join(dict.fromkeys(missing))
    return False, "域名不符"


def validate_ips(values):
    """The ordinary IP editor and the preview accept the same CIDR syntax."""
    _ip(values, "", "")


def _network(value, msg):
    base, sep, bits = value.partition("/")
    try:
        if "%" in value or (sep and not re.fullmatch(r"[0-9]{1,3}", bits)):
            raise ValueError
        ip = _literal(base)
        return ip_network((ip, int(bits) if sep else ip.max_prefixlen), strict=False)
    except ValueError:
        raise Refused(msg + "请检查 IP 或 CIDR 网段。映射 IPv4 地址的前缀最大为 32。") from None


def _ip(values, address, msg):
    found = ""
    missing = []
    for value in values:
        if value.startswith(("geoip:", "ext:", "ext-ip:")):
            require(value.partition(":")[2], msg + "地理库条件为空。")
            missing.append("地理 IP 库")
            continue
        network = _network(value, msg)
        if not isinstance(address, str) and address in network:
            found = found or value
    if found:
        return True, "IP " + found
    if isinstance(address, str):
        missing.insert(0, "实际解析 IP")
    if missing:
        return None, "缺少" + "、".join(dict.fromkeys(missing))
    return False, "IP 不在目标范围"


def _covers_atom(seen, atom):
    # Opaque predicates only match identical strings. IP coverage additionally
    # includes any parent CIDR, including coalesced adjacent sibling ranges.
    while atom not in seen:
        if isinstance(atom, str) or not atom.prefixlen:
            return False
        atom = atom.supernet()
    return True


def _remember(seen, atom):
    seen.add(atom)
    if isinstance(atom, str):
        return
    while atom.prefixlen:
        parent = atom.supernet()
        if not all(child in seen for child in parent.subnets()):
            break
        seen.add(parent)
        atom = parent


def _shadowed(seen, branch, known):
    """Prove containment at this target, network and port, never from rule names.

    Each compiled branch has two optional shared guards and at most one group
    of OR alternatives. Only reuse earlier tests whose guards are no stricter.
    """
    guards = tuple(frozenset(branch.get(k, ())) for k in ("protocol", "inboundTag"))
    field = "" if known else next(k for k in ("domain", "ip", "process") if k in branch)
    atoms = set(branch[field]) if field else {""}
    if field == "ip":
        atoms = {a if a.startswith(("geoip:", "ext:", "ext-ip:")) else _network(a, "") for a in atoms}
    needed = atoms.copy()
    for earlier, groups in seen.items():
        if any(prior and (not now or not now <= prior) for prior, now in zip(earlier, guards)):
            continue
        if "" in groups:
            return True
        if field in groups:
            needed = {a for a in needed if not _covers_atom(groups[field], a)}
            if not needed:
                return True
    bucket = seen.setdefault(guards, {}).setdefault(field, set())
    for atom in atoms:
        _remember(bucket, atom)
    return False


def _branch(b, target, port, net, number, seen):
    msg = f"第 {number} 条"
    if "domain" in b:
        answer, reason = _domain(b["domain"], target, msg)
    elif "ip" in b:
        answer, reason = _ip(b["ip"], target, msg)
    elif "process" in b:
        answer, reason = None, "缺少进程信息"
    else:
        answer, reason = True, ""
    limits = []
    if "port" in b:
        spans = editor._port_ranges(b["port"])
        require(spans and re.fullmatch(r"[0-9,-]+", b["port"]), msg + "目标端口范围无效。")
        if not any(a <= port <= z for a, z in spans):
            return False, "端口不符"
        limits.append("端口 " + b["port"])
    if "network" in b:
        if net not in b["network"].split(","):
            return False, "网络不符"
        limits.append(b["network"].upper())
    known = answer is True
    if answer is not False:
        for key, field in (("inboundTag", "入站"), ("protocol", "协议识别")):
            if key in b:
                answer = None
                limits.append("需核对" + field + " " + ", ".join(b[key]))
    if answer is None and _shadowed(seen, b, known):
        return False, "此前条件已完全覆盖此分支，不会先命中"
    return answer, "，".join(filter(None, [reason, *limits]))


def _action(p, mode, tag):
    if tag == "direct":
        return "本机直连，不经代理线路"
    if tag == "block":
        return "阻断连接，不使用线路"
    line = "未选组合，线路未定"
    if mode is not None:
        try:
            node = p["nodes"].get(mode["selected"].get(tag))
            line = "使用" + editor.label(p, mode, tag) if node and node["exit"] == tag else "未配置基础线路"
        except (KeyError, TypeError):
            raise Refused("基础线路引用不完整，无法判断线路。") from None
    return egress.labels(p, True)[tag] + "，" + line


@dataclass(frozen=True)
class Candidate:
    number: int | None
    row_id: str | None
    name: str
    tag: str
    reason: str
    certain: bool

    @property
    def title(self):
        return f"第 {self.number} 条「{self.name}」" if self.number else "未命中业务规则，使用默认出口"


@dataclass(frozen=True)
class Result:
    path: tuple[Candidate, ...]
    trace: tuple[str, ...]
    strategy: str

    @property
    def number(self):
        return self.path[0].number

    @property
    def row_id(self):
        return self.path[0].row_id

    @property
    def tag(self):
        return self.path[0].tag if self.path[0].certain else None

    def headline(self, p, mode):
        first = self.path[0]
        if not first.certain:
            return f"离线无法确定。{first.title}可能先命中，{first.reason}。"
        how = "最先命中" if first.number else ""
        return first.title + how + "，预计" + _action(p, mode, first.tag) + "。"

    def describe(self, p, mode):
        first = self.path[0]
        lines = [self.headline(p, mode)]
        if first.certain:
            lines.append("依据　" + first.reason)
        else:
            for i, item in enumerate(self.path[:-1]):
                condition = "若命中" if not i else "未排除前项覆盖。只有前项都不匹配且本条命中时"
                lines.append(
                    f"{item.title}（{item.reason}）。{condition}，预计" + _action(p, mode, item.tag) + "。"
                )
            last = self.path[-1]
            lines.append(
                "若上述条件均不匹配，"
                + last.title
                + "，预计"
                + _action(p, mode, last.tag)
                + "。依据为"
                + last.reason
                + "。"
            )
        lines.append(
            "域名策略 "
            + self.strategy
            + "。按业务规则顺序判断，后项仅在前项不匹配时适用。线路故障不会触发下一条。"
        )
        if any("实际解析 IP" in c.reason for c in self.path):
            lines.append(
                {
                    "AsIs": "AsIs 不主动解析。只提交域名且没有 IP 时，排除 IP 分支。",
                    "IPIfNonMatch": "IPIfNonMatch 先按域名匹配，仅首轮未命中时才尝试解析。已带 IP 的请求可能不同。",
                    "IPOnDemand": "IPOnDemand 遇到需要 IP 的条件时可能解析。这里不查询 DNS。",
                }[self.strategy]
            )
        lines.extend(self.trace)
        return "\n".join(lines)


def analyze(p, target, port=443, net="tcp"):
    target = _target(target)
    require(
        type(port) in (str, int) and re.fullmatch(r"[0-9]{1,5}", str(port)) and 1 <= int(port) <= 65535,
        "目标端口请填写 1 到 65535 的整数。",
    )
    require(net in ("tcp", "udp"), "请选择 TCP 或 UDP。")
    require(
        isinstance(p, dict)
        and p.get("schema") == 3
        and p.get("default") in egress.labels(p, True)
        and p.get("domainStrategy") in policy.STRATEGIES,
        "规则集版本、默认出口或域名策略无效。",
    )
    rows = policy.normalize(p.get("rules"))
    if "rule_ids" in p:
        require(
            isinstance(p["rule_ids"], list)
            and all(isinstance(i, str) for i in p["rule_ids"])
            and "origins" in p,
            "规则标识不完整。",
        )
        books.check_rows(p)
    ids = p.get("rule_ids", [None] * len(rows))
    # Use exactly the compiler's expansion and validation. The selected inbound
    # cannot be inferred offline, so its presence is always conditional here.
    tags = {t for row in rows for t in row.get("inboundTag", [])}
    compiled = policy.indexed_rules(rows, {k: k for k in egress.labels(p, True)}, tags)
    seen = {}
    tests = {
        i: [_branch(b, target, int(port), net, i, seen) for _, b in branches]
        for i, branches in groupby(compiled, lambda pair: pair[0])
    }
    path = []
    trace = []
    for number, row in enumerate(rows, 1):
        name = row.get("remarks") or "未命名"
        prefix = f"第 {number} 条「{name}」　"
        if number not in tests:
            trace.append(prefix + ("已停用" if not row["enabled"] else "仅 DNS，不参与业务路由"))
            continue
        if path and path[-1].certain:
            break
        checks = tests[number]
        # All the alternative branches of a single source row share their action.
        # A definite one is sufficient even if another branch is unresolved.
        yes = next((why for ok, why in checks if ok), None)
        maybe = [why for ok, why in checks if ok is None]
        if not yes and not maybe:
            trace.append(prefix + "、".join(dict.fromkeys(why for _, why in checks)))
            continue
        reason = yes or "或".join(dict.fromkeys(maybe))
        if len(checks) > 1:
            reason += "（同条分支任选其一，端口和网络限制共用）"
        if editor.catchall(row):
            reason = "兜底，" + reason
        path.append(Candidate(number, ids[number - 1], name, row["outboundTag"], reason, bool(yes)))
    if not path or not path[-1].certain:
        path.append(Candidate(None, None, "", p["default"], "按这套规则的默认设置", True))
    return Result(tuple(path), tuple(trace), p["domainStrategy"])
