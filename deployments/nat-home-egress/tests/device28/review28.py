"""Offline evidence review for #28. Never opens a socket, requests elevation or manages processes."""

from pathlib import Path
import json
import re
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from matrix_device28 import (  # noqa: E402
    BLOCKED,
    FAULTS,
    FIELDS,
    LANES,
    MOVED,
    ORIGINAL,
    PROTOCOLS,
    TRIALS,
    UPDATE,
    Rejected,
    cases,
    inputs,
    native,
    phases,
    ppm_ports,
    requests,
    require,
    sha,
)

MAX_BYTES = 2 * 1024 * 1024
MALFORMED = "记录不完整、字段未知或格式错误"
SCOPE = "缺少授权、控制台、外部看护或受控接收端"
OWNER = "处理链、进程时间或监听归属不一致"
DEVICE = "网卡归属、路由覆盖或恢复对照不完整"
TRAFFIC = "路径、编号、上游或接收观测不完整"
DEPENDENCY = "缺少上一阶段原件，或试验条件变化"
PLAN = "未使用同一份工作台方案或独立 PPM 端口"
CHECKS = "authorized console restorePoint externalGuard receivers directMonitor stopOnFault"
PRECHECK = "staticBothWays stalePair partialCoverage conflict extraCore reviewedBothCopies"
FRAME = "point ms selected running guiTun bytesMatch prePort instance owners adapters coverage system ppm receipts"
BASE = "point role protocol key fromMs untilMs parent flow listeners"
META = "format version origin run os trial gui core ppmVersion lane previous controls precheck operations scenarios"


def encode(data):
    return (
        json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


def exact(value, names):
    require(type(value) is dict and set(value) == set(names.split()), MALFORMED)


def number(value, lowest=1, highest=86_400_000):
    require(type(value) is int and lowest <= value <= highest, MALFORMED)
    return value


def unique(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out, MALFORMED)
        out[key] = value
    return out


def invalid(_):
    raise Rejected(MALFORMED)


def parse(raw):
    require(type(raw) is bytes and 0 < len(raw) <= MAX_BYTES, MALFORMED)
    try:
        return json.loads(
            raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid, parse_float=invalid
        )
    except (ValueError, RecursionError, OverflowError):
        raise Rejected(MALFORMED) from None


def load(path):
    path = Path(path)
    require(not path.anchor.startswith("\\\\") and ".." not in path.parts, MALFORMED)
    for f in (*path.absolute().parents, path):
        s = f.lstat()
        require(
            not stat.S_ISLNK(s.st_mode)
            and not getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            MALFORMED,
        )
    require(stat.S_ISREG(s.st_mode) and 0 < s.st_size <= MAX_BYTES and s.st_nlink == 1, MALFORMED)
    with path.open("rb") as f:
        return f.read(MAX_BYTES + 1)


def all_true(obj, keys):
    exact(obj, keys)
    require(all(v is True for v in obj.values()), SCOPE)


def engines(items, lane, start, end):
    """Use per-run instance ordinals, derived from PID + creation time on the isolated machine."""
    require(isinstance(items, list) and 1 <= len(items) <= 120, OWNER)
    registered, primary, companion = {}, [], []
    for entry in items:
        exact(entry, BASE)
        key = number(entry["key"])
        a, b = number(entry["fromMs"]), number(entry["untilMs"])
        require(key not in registered and start < a < b <= end, OWNER)
        registered[key] = entry
        role = entry["role"]
        require(entry["point"] in ("validation", "service", "independent"), OWNER)
        if role == "validator":
            require(
                entry["parent"] == "workbench"
                and entry["point"] == "validation"
                and entry["protocol"] in ("version", "syntax")
                and entry["flow"] is False
                and entry["listeners"] == [],
                OWNER,
            )
            continue
        require(entry["flow"] is True and isinstance(entry["listeners"], list), OWNER)
        if role == "xray":
            require(
                entry["point"] == "service"
                and entry["parent"] == "v2rayN"
                and entry["protocol"] in PROTOCOLS,
                OWNER,
            )
            primary.append((a, b))
        elif role == "ppm":
            require(
                lane != "workbench"
                and entry["point"] == "independent"
                and entry["parent"] == "PPM"
                and entry["protocol"] == "independent",
                OWNER,
            )
            companion.append((a, b))
        else:
            raise Rejected(OWNER)
        ports = entry["listeners"]
        require(len(ports) == 2 and len({number(p, 1, 65535) for p in ports}) == 2, OWNER)
    for seq in (primary, companion):
        seq.sort()
        require(all(stop <= nxt for (_, stop), (nxt, _) in zip(seq, seq[1:])), OWNER)
    require(primary and bool(companion) == (lane != "workbench"), OWNER)
    return registered


def sample(frame, phase, case, active, seen, bindings):
    exact(frame, FRAME)
    require(frame["point"] == phase, MALFORMED)
    mains = [m for m in active if m["role"] == "xray"]
    is_native = native(phase)
    stopped = phase in ("before", "after", *FAULTS) and not (
        phase == "permission-denied" and frame["running"] == "ordinary"
    )
    shape = "stopped" if stopped else "native" if is_native else "ordinary"
    key = number(frame["instance"], 0)
    armed = (
        phase in ("return", "armed") and case not in ("permission-denied", "initialization-failed")
    ) or is_native
    require(
        frame["guiTun"] is armed
        and frame["prePort"] is None
        and frame["running"] == shape
        and frame["bytesMatch"] is True,
        OWNER,
    )
    selected = frame["selected"]
    if stopped:
        require(
            selected == 0 and type(selected) is int and not mains and key == 0 and frame["owners"] == [],
            OWNER,
        )
    else:
        proto = case if case in PROTOCOLS else "VLESS"
        if (
            is_native
            and case in ("fixed", "exchange")
            and phase in ("reload", "stop-A", "A-unavailable", "stop-PPM")
        ):
            proto = "HY2"
        require(len(mains) == 1 and mains[0]["key"] == key and mains[0]["protocol"] == proto, OWNER)
        require(number(selected) and bindings.setdefault((shape, proto), selected) == selected, OWNER)
        require(len(set(bindings.values())) == len(bindings), OWNER)
        owners = frame["owners"]
        require(
            isinstance(owners, list) and len(owners) == 2 and all(number(x) == key for x in owners), OWNER
        )
        seen.add(key)
    devices = frame["adapters"]
    require(
        type(devices) is list
        and all(number(v) for v in devices)
        and devices == ([key] if is_native else []),
        DEVICE,
    )
    require(frame["coverage"] == ("complete-v4-v6" if is_native else "baseline"), DEVICE)
    expected = {k: "expected-native" if is_native and k in MOVED else "baseline" for k in FIELDS}
    require(frame["system"] == expected, DEVICE)
    return key


def ppm(frame, phase, lane, active, seen, ports):
    obs = frame["ppm"]
    independent = [m for m in active if m["role"] == "ppm"]
    expected = ppm_ports(phase, lane)
    if not expected:
        require(not independent and obs is None, PLAN)
        return
    exact(obs, "ports sameExecutable independent noTun upstreamTrace imported update")
    require(
        len(independent) == 1
        and all(obs[k] is True for k in ("sameExecutable", "independent", "noTun", "upstreamTrace")),
        PLAN,
    )
    proc = independent[0]
    key = proc["key"]
    seen.add(key)
    mapping = dict(zip(("A", "B"), proc["listeners"]))
    require(ports.setdefault("ppm", mapping) == mapping, PLAN)
    require(set(ports["main"]).isdisjoint(mapping.values()), PLAN)
    rows = obs["ports"]
    require(type(rows) is dict and set(rows) == set(expected), PLAN)
    for role in expected:
        row = rows[role]
        exact(row, "port owner")
        require(number(row["port"]) == mapping[role] and number(row["owner"]) == key, PLAN)
    require(
        obs["imported"] == (ORIGINAL if lane == "exchange" else "")
        and obs["update"] == (UPDATE if lane == "exchange" and phase == "change-A" else ""),
        PLAN,
    )


class Streams:
    """Only the immediately preceding, validated control can anchor an old-flow claim."""

    def __init__(self):
        self.seen = set()
        self.current = {}
        self.prior = {}

    def advance(self):
        self.prior, self.current = self.current, {}

    def observe(self, row, frame, lane, negative, closed):
        connection = row["connection"]
        entry = row["entry"]
        client = (row["evidence"]["appInstance"], row["evidence"]["appImage"])
        service = frame["instance"]
        if entry.startswith("ppm-"):
            role = entry[-1]
            ports = frame["ppm"]["ports"] if frame["ppm"] else {}
            service = ports.get(role, {}).get("owner")
        if not row["old"]:
            require(connection not in self.seen, TRAFFIC)
            self.seen.add(connection)
            if not negative:
                require(service, OWNER)
                self.current[row["case"]] = (
                    connection,
                    entry,
                    row["input"],
                    row["addressGroup"],
                    row["destination"],
                    client,
                    service,
                )
            return

        # A closed native connection is evidence of the old instance exiting, never
        # evidence that a new one inherited it. For a live flow the owner must span
        # both observations. Engine keys are unique, nonoverlapping PID+birth pairs.
        if lane == "workbench":
            source = "specified-sni"
        else:
            source = entry[-1] + ("-fixed" if lane == "fixed" else "-org")
        old = self.prior.pop(source, None)
        require(
            old and old[:4] == (connection, entry, row["input"], row["addressGroup"]) and client == old[5],
            TRAFFIC,
        )
        if not closed:
            require(row["destination"] == old[4] and service == old[6], TRAFFIC)


def receipt(row, expected, frame, lane, requests_seen, streams, apps, protocol):
    exact(row, " ".join(expected) + " id connection evidence")
    number(row["id"])
    require(row["id"] not in requests_seen, TRAFFIC)
    requests_seen.add(row["id"])
    number(row["connection"])
    entry, decision = expected["entry"], expected["decision"]
    require(
        row["old"] is expected["old"]
        and type(row["addressGroup"]) is int
        and all(row[k] == value for k, value in expected.items()),
        TRAFFIC,
    )
    here = row["evidence"]
    exact(
        here,
        "path received echoed accidentalDirect upstreams interfaceOwner dnsTrace systemProxy "
        "secondTun duplicate windowMs appInstance appImage protocol h3Response "
        "streamSurvivedHop observedHopPorts clientRef pathRef serverRef receiverRef dnsRef observations",
    )
    number(here["windowMs"], 500, 120000)
    require(
        here["systemProxy"] is False
        and here["accidentalDirect"] is False
        and here["duplicate"] is False
        and here["secondTun"] is False
        and here["dnsTrace"] == row["dns"],
        TRAFFIC,
    )
    via_ppm = entry.startswith("ppm-")
    owner = frame["instance"] if entry == "device" else 0
    require(type(here["interfaceOwner"]) is int and here["interfaceOwner"] == owner, TRAFFIC)
    closed = here["received"] == "closed"
    if closed:
        require(
            decision == "closed"
            or (decision == "prior" and frame["point"] == "change-A" and entry == "ppm-A"),
            TRAFFIC,
        )
    negative = decision in BLOCKED or closed
    query = row["id"]
    require(number(here["clientRef"]) == number(here["pathRef"]) == query, TRAFFIC)
    require(
        number(here["serverRef"], 0) == number(here["receiverRef"], 0) == (0 if negative else query),
        TRAFFIC,
    )
    require(number(here["dnsRef"], 0) == (query if row["dns"] != "none" else 0), TRAFFIC)
    require(number(here["observations"], 0) == int(not negative), TRAFFIC)
    instance = number(here["appInstance"])
    image = number(here["appImage"])
    if entry in ("device", "ppm-A", "ppm-B"):
        require(apps.setdefault(entry, (instance, image)) == (instance, image), TRAFFIC)
        require(len({slot[0] for slot in apps.values()}) == len(apps), TRAFFIC)
    if via_ppm:
        require(lane != "workbench", PLAN)
        if "ppm-A" in apps and "ppm-B" in apps:
            require(apps["ppm-A"][1] == apps["ppm-B"][1], PLAN)
    channel = "PPM" if via_ppm else "VLESS" if protocol == "four" else protocol
    require(here["protocol"] == ("none" if negative else channel), TRAFFIC)
    require(here["h3Response"] is (expected["input"] == "h3-other" and not negative), TRAFFIC)
    hop = not negative and channel == "HY2-hop"
    count = number(here["observedHopPorts"], 0, 65535)
    require(here["streamSurvivedHop"] is hop and (count >= 2 if hop else count == 0), TRAFFIC)
    wanted = entry if via_ppm else "xray-device" if entry == "device" else "xray-" + entry
    require(here["path"] == wanted, TRAFFIC)
    require(here["echoed"] is (not negative), TRAFFIC)
    require(number(here["upstreams"], 0, 1) == (0 if negative else 1), TRAFFIC)
    result = "closed" if closed else "none" if negative else expected["destination"]
    require(here["received"] == result and (decision != "closed" or closed), TRAFFIC)
    streams.observe(row, frame, lane, negative, closed)


def scenario(data, lane, case, plans, request_ids):
    exact(data, "case timeline observations guard originals elevation recovery")
    require(
        data["elevation"] == ("prompt-denied" if case == "permission-denied" else "verified-admin"), SCOPE
    )
    require(data["case"] == case, MALFORMED)
    all_true(data["originals"], "threeOrdinary threeBindings networkRestored")
    guard = data["guard"]
    exact(guard, "deadlineMs failureMs stoppedMs restoredMs timeoutHandled")
    start = number(guard["failureMs"], 0)
    stop = number(guard["stoppedMs"])
    end = number(guard["restoredMs"])
    limit = number(guard["deadlineMs"])
    require(stop < end <= limit and guard["timeoutHandled"] is (case == "watchdog-expired"), SCOPE)
    points = data["observations"]
    order = phases(case)
    require(isinstance(points, list) and len(points) == len(order), MALFORMED)
    for entry in points:
        exact(entry, FRAME)
    dates = [number(frame["ms"]) for frame in points]
    require(sorted(set(dates)) == dates and dates[-1] == end, SCOPE)
    engine = engines(data["timeline"], lane, dates[0], dates[-1])
    observed, ports, owners, bindings, apps = set(), {}, {}, {}, {}
    streams = Streams()
    times = dict(zip(order, dates))
    recovery = data["recovery"]
    exact(recovery, "selectOrdinaryMs reloadMs disableMs")
    selected, refreshed, off = (number(recovery[k]) for k in ("selectOrdinaryMs", "reloadMs", "disableMs"))
    require(times[order[-4]] < selected < refreshed <= times["return"] < off <= times["off"], DEVICE)
    if case in FAULTS:
        require(start == times[case] and start <= stop < selected, SCOPE)
    else:
        require(start == 0 and times["off"] <= stop < end, SCOPE)
    for phase, frame in zip(order, points):
        now = frame["ms"]
        active = [e for e in engine.values() if e["fromMs"] <= now < e["untilMs"]]
        key = sample(frame, phase, case, active, observed, bindings)
        if phase == "return":
            require(refreshed <= engine[key]["fromMs"] <= now, OWNER)
        if phase == "off" and key != owners["return"]:
            require(off <= engine[key]["fromMs"] <= now, OWNER)
        owners[phase] = key
        streams.advance()
        if key:
            require(ports.setdefault("main", engine[key]["listeners"]) == engine[key]["listeners"], OWNER)
        ppm(frame, phase, lane, active, observed, ports)
        rows = frame["receipts"]
        expected = list(requests(case, phase, plans))
        if case in FAULTS and now >= start:
            expected = []  # even the ordinary recovery probe waits for a fresh healthy test
        require(isinstance(rows, list) and len(rows) == len(expected), TRAFFIC)
        for row, wanted in zip(rows, expected):
            receipt(row, wanted, frame, lane, request_ids, streams, apps, engine[key]["protocol"])
    require(observed == {k for k, v in engine.items() if v["role"] != "validator"}, OWNER)
    for left, right in (("armed", "native"), ("native", "reload"), ("ordinary", "return")):
        if left in owners and right in owners:
            require(owners[left] != owners[right], OWNER)
    if lane != "workbench":
        require(
            owners["native"] == owners["change-A"] == owners["restore-A"]
            and owners["reload"] == owners["stop-A"] == owners["A-unavailable"] == owners["stop-PPM"],
            OWNER,
        )


def review(raws):
    """Strict shape, causality and receipt check. It deliberately has no acceptance state."""
    plans = inputs()
    require(len(raws) <= len(LANES), DEPENDENCY)
    identity, ppm_version, previous = None, None, ""
    stages = []
    origin = "none"
    for raw, lane in zip(raws, LANES):
        doc = parse(raw)
        exact(doc, META)
        require(
            doc["format"] == "isolated-native-evidence"
            and type(doc["version"]) is int
            and doc["version"] == 1,
            MALFORMED,
        )
        require(doc["lane"] == lane and doc["previous"] == previous, DEPENDENCY)
        origin = doc["origin"]
        require(origin in ("simulation", "isolated"), MALFORMED)
        number(doc["run"], 0)
        if origin == "simulation":
            require(doc["os"] == "fictional" and doc["run"] == 0, MALFORMED)
        else:
            require(
                doc["run"] > 0
                and isinstance(doc["os"], str)
                and re.fullmatch(r"10\.0\.[0-9]{4,6}(?:\.[0-9]{1,6})?", doc["os"]),
                MALFORMED,
            )
        current = (origin, doc["run"], doc["os"], doc["trial"], doc["gui"], doc["core"])
        require(
            doc["trial"] in TRIALS
            and current[4:] == ("7.25.6", "26.10.10")
            and identity in (None, current),
            DEPENDENCY,
        )
        identity = current
        if lane != "workbench":
            v = doc["ppmVersion"]
            require(
                isinstance(v, str)
                and re.fullmatch(r"(?:preview\.[0-9]{1,4}|[0-9.]{3,15})", v)
                and ppm_version in (None, v),
                PLAN,
            )
            ppm_version = v
        else:
            require(doc["ppmVersion"] is None, PLAN)
        all_true(doc["controls"], CHECKS)
        all_true(doc["precheck"], PRECHECK)
        actions = doc["operations"]
        exact(actions, "enter return reload")
        for count in actions.values():
            number(count, 1, 100)
        tasks = doc["scenarios"]
        require(isinstance(tasks, list) and len(tasks) == len(cases(lane)), MALFORMED)
        ids = set()
        for item, case in zip(tasks, cases(lane)):
            scenario(item, lane, case, plans, ids)
        stages.append(lane)
        previous = sha(raw)
    i = len(stages) if origin == "isolated" else 0
    following = (*LANES, "independent-review")[i]
    return dict(accepted=False, origin=origin, consistent=stages, next=following)


def main(paths):
    try:
        require(len(paths) <= 3, DEPENDENCY)
        status = review([load(Path(name)) for name in paths])
    except (OSError, Rejected, ValueError, OverflowError) as error:
        print("停止核对 ·", str(error) if isinstance(error, Rejected) else "输入不可读取")
        return 2
    print(json.dumps(status, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
