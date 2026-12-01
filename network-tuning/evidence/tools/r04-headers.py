#!/usr/bin/env python3
"""Compare sanitized R04 header CSVs without interpreting capture gaps as wire loss."""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import groupby
import json
from pathlib import Path
import re


CLIENT, SERVER = "client_to_server", "server_to_client"
DIRECTIONS = (CLIENT, SERVER)
SYN, ACK = 2, 16
MODULUS, HALF = 1 << 32, 1 << 31
REQUIRED = set("utc side endpoint direction flow_id src_port dst_port seq ack flags payload_bytes "
               "sack_blocks wire_bytes captured_bytes".split())
ISO_STAMP = re.compile(r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})(?:\.([0-9]{1,9}))?(Z|[+-][0-9]{2}:[0-9]{2})")
OPAQUE_ID = re.compile(r"[A-Za-z0-9_-]{1,80}")
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def parse_stamp(value):
    match = ISO_STAMP.fullmatch(value)
    if not match:
        raise ValueError("invalid_timestamp")
    whole, fraction, zone = match.groups()
    delta = datetime.fromisoformat(whole + zone.replace("Z", "+00:00")) - EPOCH
    return (delta.days * 86400 + delta.seconds) * 1_000_000_000 + int((fraction or "").ljust(9, "0"))


def unsigned(value, maximum):
    if not re.fullmatch(r"[0-9]{1,10}", value):
        raise ValueError("invalid_integer")
    number = int(value)
    if number > maximum:
        raise ValueError("integer_out_of_range")
    return number


def read_sacks(value):
    if not value:
        return ()
    blocks = value.split("|")
    if len(blocks) > 4:
        raise ValueError("invalid_sack_blocks")
    output = []
    for block in blocks:
        left, right = (unsigned(field, MODULUS - 1) for field in block.split(":"))
        if not 0 < (right - left) % MODULUS < HALF:
            raise ValueError("invalid_sack_width")
        output.append((left, right))
    return tuple(output)


@dataclass(frozen=True)
class Packet:
    stamp: int
    direction: str
    client_port: int
    service_port: int
    seq: int
    ack: int
    flags: int
    payload: int
    sacks: tuple
    copy_id: tuple
    inferred_length: bool

    def copy_key(self):
        return (self.copy_id, self.direction, self.client_port, self.service_port, self.seq,
                self.ack, self.flags, self.payload, self.sacks)


@dataclass
class Flow:
    endpoint: str
    packets: list
    copies: int
    capture_span: tuple


@dataclass
class Capture:
    flows: list
    health: dict


def parse_csv(source, side):
    reader = csv.DictReader(source, strict=True)
    if not REQUIRED.issubset(reader.fieldnames or ()):
        raise ValueError("missing_header_fields")
    health = Counter()
    groups = defaultdict(list)
    first_stamp = last_stamp = None
    for row in reader:
        health["rows"] += 1
        try:
            if None in row or any(row[field] is None for field in REQUIRED):
                raise ValueError("truncated_csv_row")
            endpoint, direction = row["endpoint"], row["direction"]
            if row["side"] != side or endpoint not in {"CS", "YT"} or direction not in DIRECTIONS:
                raise ValueError("unrecognized_scope")
            if not OPAQUE_ID.fullmatch(row["flow_id"]):
                raise ValueError("invalid_flow_id")
            start = parse_stamp(row["utc"])
            src, dst = (unsigned(row[k], 65535) for k in ("src_port", "dst_port"))
            if min(src, dst) == 0:
                raise ValueError("invalid_port")
            client, service = (src, dst) if direction == CLIENT else (dst, src)
            seq, ack = (unsigned(row[k], MODULUS - 1) for k in ("seq", "ack"))
            flag_text = row["flags"]
            flags = int(flag_text, 16) if re.fullmatch(r"0[xX][A-Fa-f0-9]{1,3}", flag_text) else unsigned(flag_text, 511)
            if flags > 511:
                raise ValueError("invalid_flags")
            payload, wire, captured = (unsigned(row[k], 1 << 24) for k in ("payload_bytes", "wire_bytes", "captured_bytes"))
            try:
                sacks = read_sacks(row["sack_blocks"])
            except ValueError:
                health["rows_with_unusable_sack_field"] += 1
                sacks = ()
            raw_copy_id = row.get("packet_group_id") or row.get("pktmon_group_id") or ""
            section = row.get("capture_section") or ""
            copy_id = (section, raw_copy_id) if OPAQUE_ID.fullmatch(raw_copy_id) else ()
            inferred_length = row.get("payload_length_source") == "record_wire_length_zero_ipv4"
        except (ValueError, OverflowError):
            health["invalid_rows"] += 1
            continue
        groups[endpoint, row["flow_id"]].append(Packet(start, direction, client, service, seq, ack, flags, payload, sacks, copy_id, inferred_length))
        first_stamp = start if first_stamp is None else min(first_stamp, start)
        last_stamp = start if last_stamp is None else max(last_stamp, start)
        health["valid_rows"] += 1
        if captured < wire:
            health["rows_with_truncated_frame_snapshot"] += 1
        if row.get("tcp_options_state") in {"truncated", "malformed"}:
            health["rows_with_unusable_or_partial_tcp_options"] += 1
        if inferred_length:
            health["rows_using_inferred_payload_length"] += 1

    flows = []
    for (endpoint, _), packets in groups.items():
        if any(a.stamp > b.stamp for a, b in zip(packets, packets[1:])):
            health["flows_with_rows_out_of_timestamp_order"] += 1
        unique, observed = [], set()
        copies = 0
        for packet in sorted(packets, key=lambda item: item.stamp):
            if packet.copy_id:
                key = packet.copy_key()
                if key in observed:
                    copies += 1
                    continue
                observed.add(key)
            unique.append(packet)
        flows.append(Flow(endpoint, unique, copies, (first_stamp, last_stamp)))
    health["flows"] = len(flows)
    return Capture(flows, dict(health))


@dataclass(frozen=True)
class Handshake:
    client_isn: int
    server_isn: int
    client_port: int
    service_port: int
    syn_stamps: tuple
    synack_stamps: tuple


def find_handshake(flow):
    ports = {(p.client_port, p.service_port) for p in flow.packets}
    syn = [p for p in flow.packets if p.direction == CLIENT and p.flags & (SYN | ACK) == SYN]
    synack = [p for p in flow.packets if p.direction == SERVER and p.flags & (SYN | ACK) == SYN | ACK]
    initial = {p.seq for p in syn}
    response = {(p.seq, p.ack) for p in synack}
    if len(ports) > 1 or len(initial) > 1 or len(response) > 1:
        return None, "ambiguous_local_handshake"
    if not syn or not synack:
        return None, "incomplete_handshake"
    client, server = syn[0].seq, synack[0].seq
    if synack[0].ack != (client + 1) % MODULUS or synack[0].stamp < syn[0].stamp:
        return None, "inconsistent_handshake"
    final = any(p.direction == CLIENT and p.flags & (SYN | ACK) == ACK
                and p.ack == (server + 1) % MODULUS and p.stamp >= synack[0].stamp for p in flow.packets)
    if not final:
        return None, "incomplete_handshake"
    client_port, service_port = next(iter(ports))
    return Handshake(client, server, client_port, service_port,
                     tuple(p.stamp for p in syn), tuple(p.stamp for p in synack)), None


def clock_bounds(windows, server):
    observations = (windows.syn_stamps, windows.synack_stamps, server.syn_stamps, server.synack_stamps)
    if any(len(stamps) != 1 for stamps in observations):
        return "repeated_handshake_observations", None
    lower = server.synack_stamps[0] - windows.synack_stamps[0]
    upper = server.syn_stamps[0] - windows.syn_stamps[0]
    if lower > upper:
        return "inconsistent_handshake_time_bounds", None
    return "conditional_handshake_bound", (lower, upper)


class Intervals:
    """Non-overlapping half-open byte spans, with touching spans merged."""

    def __init__(self):
        self.ranges = []

    def intersections(self, lo, hi):
        if lo >= hi:
            return
        index = max(bisect_left(self.ranges, (lo, -1)) - 1, 0)
        while index < len(self.ranges):
            left, right = self.ranges[index]
            if left >= hi:
                break
            if right > lo:
                yield max(left, lo), min(right, hi)
            index += 1

    def add(self, lo, hi):
        if lo >= hi:
            return
        start = bisect_left(self.ranges, (lo, -1))
        if start and self.ranges[start - 1][1] >= lo:
            start -= 1
        stop = start
        while stop < len(self.ranges) and self.ranges[stop][0] <= hi:
            left, right = self.ranges[stop]
            lo, hi = min(lo, left), max(hi, right)
            stop += 1
        self.ranges[start:stop] = [(lo, hi)]

    def size(self):
        return sum(hi - lo for lo, hi in self.ranges)

    def overlap(self, lo, hi):
        if hi <= lo:
            return 0
        return sum(right - left for left, right in self.intersections(lo, hi))

    def add_missing_from(self, other, lo, hi):
        for left, right in other.intersections(lo, hi):
            self.add(lo, left)
            lo = right
        self.add(lo, hi)


def relative(value, base):
    offset = (value - base) % MODULUS
    return offset if offset < HALF else None


def relative_payload(packet, base):
    left = relative(packet.seq + bool(packet.flags & SYN), base)
    if left is None or left + packet.payload >= HALF:
        return None
    return left, left + packet.payload


def acknowledgment(packet, base):
    cum = relative(packet.ack, base)
    if cum is None:
        return None
    blocks = []
    for raw_start, raw_end in packet.sacks:
        start = relative(raw_start, base)
        end = relative(raw_end, base)
        if start is None or end is None or end <= start:
            return cum, [], None
        blocks.append((start, end))
    duplicate = None
    if blocks:
        start, end = blocks[0]
        if end <= cum or (len(blocks) > 1 and cum <= blocks[1][0] <= start < end <= blocks[1][1]):
            duplicate = blocks.pop(0)
    return cum, [(lo, hi) for lo, hi in blocks if lo >= cum], duplicate


def inspect_direction(packets, direction, base):
    payload, duplicate, acked, dsack_missing = (Intervals() for _ in range(4))
    sack_gaps, dsack_spans = set(), set()
    high_water = 0
    observations = dict(
        payload_observations=0, repeated_payload_observations=0, repeated_payload_bytes=0,
        repeated_payload_bytes_acknowledged_before_observation=0,
        new_payload_below_prior_high_water_observations=0, sequence_range_unusable=0,
        payload_observations_using_inferred_length=0,
    )
    dsack_count = 0
    for _, events in groupby(packets, key=lambda packet: packet.stamp):
        batch = list(events)
        acks = []
        for packet in batch:
            if packet.direction != direction and packet.flags & ACK:
                report = acknowledgment(packet, base)
                if report is None:
                    continue
                cum, sacks, dsack = report
                acks.append((cum, sacks))
                beyond = [left for left, _ in sacks if left > cum]
                if beyond:
                    sack_gaps.add((cum, min(beyond)))
                if dsack:
                    dsack_count += 1
                    dsack_spans.add(dsack)
                    dsack_missing.add_missing_from(duplicate, *dsack)
        next_high_water = high_water
        for packet in batch:
            if packet.direction != direction or not packet.payload:
                continue
            interval = relative_payload(packet, base)
            if interval is None:
                observations["sequence_range_unusable"] += 1
                continue
            lo, hi = interval
            observations["payload_observations"] += 1
            observations["payload_observations_using_inferred_length"] += packet.inferred_length
            repeated = list(payload.intersections(lo, hi))
            if repeated:
                observations["repeated_payload_observations"] += 1
                for left, right in repeated:
                    observations["repeated_payload_bytes"] += right - left
                    observations["repeated_payload_bytes_acknowledged_before_observation"] += acked.overlap(left, right)
                    duplicate.add(left, right)
            earlier_hi = min(hi, high_water)
            if earlier_hi > lo and payload.overlap(lo, earlier_hi) < earlier_hi - lo:
                observations["new_payload_below_prior_high_water_observations"] += 1
            payload.add(lo, hi)
            next_high_water = max(next_high_water, hi)
        high_water = next_high_water
        for cum, sacks in acks:
            acked.add(0, cum)
            for lo, hi in sacks:
                acked.add(lo, hi)

    observations["unique_payload_bytes"] = payload.size()
    observations["repeated_payload_bytes_with_prior_delivery_unresolved"] = (
        observations["repeated_payload_bytes"] - observations["repeated_payload_bytes_acknowledged_before_observation"]
    )
    dsack_union = Intervals()
    for lo, hi in dsack_spans:
        dsack_union.add(lo, hi)
    reports = dict(sack_gap_distinct_reports=len(sack_gaps), dsack_distinct_intervals=len(dsack_spans),
                   dsack_observations=dsack_count, dsack_unique_bytes=dsack_union.size(),
                   dsack_unique_bytes_without_two_prior_receiver_copies=dsack_missing.size())
    return payload, observations, reports


class FirstSends:
    """Keep the first capture timestamp for each observed sender byte span."""

    def __init__(self):
        self.spans = []

    def observe(self, lo, hi, packet):
        index = max(0, bisect_left(self.spans, (lo,)) - 1)
        overlaps, new_spans = [], []
        cursor = lo
        while index < len(self.spans):
            left, right, stamp, inferred = self.spans[index]
            if left >= hi:
                break
            if right > lo:
                a, b = max(left, lo), min(right, hi)
                overlaps.append((a, b, stamp, inferred))
                if cursor < a:
                    new_spans.append((cursor, a, packet.stamp, packet.inferred_length))
                cursor = b
            index += 1
        if cursor < hi:
            new_spans.append((cursor, hi, packet.stamp, packet.inferred_length))
        for entry in new_spans:
            self.spans.insert(bisect_left(self.spans, entry), entry)
        return overlaps


def receiver_events(packets, direction, base):
    """Track receiver observations and locally ordered ACKs that cover observed data."""
    possible, confirmed, gaps = [], [], []
    seen, out_of_order, dsacks = Intervals(), Intervals(), Intervals()
    high_water = 0
    for stamp, batch in groupby(packets, key=lambda packet: packet.stamp):
        payloads = []
        for packet in batch:
            if packet.direction == direction and packet.payload:
                extent = relative_payload(packet, base)
                if extent:
                    payloads.append((extent, packet.inferred_length))
            elif packet.direction != direction and packet.flags & ACK:
                report = acknowledgment(packet, base)
                if report is None:
                    continue
                cum, sacks, dsack = report
                later = [left for left, _ in sacks if left > cum]
                if later:
                    gaps.append((stamp, cum, min(later)))
                if dsack:
                    dsacks.add(*dsack)
                for lo, hi in [(0, cum)] + sacks:
                    if hi > lo:
                        possible.append((stamp, lo, hi))
                    confirmed.extend((stamp, a, b) for a, b in seen.intersections(lo, hi))
        next_high_water = high_water
        for (lo, hi), inferred in payloads:
            possible.append((stamp, lo, hi))
            if not inferred:
                out_of_order.add_missing_from(seen, lo, min(hi, high_water))
                seen.add(lo, hi)
                next_high_water = max(next_high_water, hi)
        high_water = next_high_water
    return possible, confirmed, gaps, out_of_order, dsacks


def count_unclassified(coverage, used, lo, hi):
    count = 0
    for left, right in coverage.intersections(lo, hi):
        count += right - left - used.overlap(left, right)
        used.add(left, right)
    return count


def repeat_evidence(sender, receiver, direction, base, offset):
    keys = (
        "sender_covering_ack_observed",
        "receiver_data_and_covering_report_without_sender_coverage",
        "receiver_gap_and_earlier_data_unobserved",
        "ambiguous",
    )
    classes = {key: {"observations_touching": 0, "bytes": 0} for key in keys}
    cross_checks = {key: {"observations_touching": 0, "bytes": 0} for key in (
        "overlapping_out_of_order_data", "overlapping_dsack_report",
    )}
    first_seen, local_ack = FirstSends(), Intervals()
    possible, confirmed, gaps, out_of_order, dsacks = receiver_events(receiver.packets, direction, base)
    gap_times = [stamp for stamp, _, _ in gaps]
    possible_rx, covered_at_rx = Intervals(), Intervals()
    pi = ci = 0
    repeated_count = repeated_bytes = unbracketed = 0
    for stamp, batch in groupby(sender.packets, key=lambda packet: packet.stamp):
        outgoing, reports = [], []
        for packet in batch:
            if packet.direction == direction and packet.payload:
                outgoing.append(packet)
            elif packet.direction != direction and packet.flags & ACK:
                report = acknowledgment(packet, base)
                if report:
                    reports.append(report)
        for packet in outgoing:
            extent = relative_payload(packet, base)
            if not extent:
                continue
            earlier = first_seen.observe(*extent, packet)
            if not earlier:
                continue
            if offset:
                soonest, latest = offset
                while pi < len(possible) and possible[pi][0] + soonest <= stamp:
                    _, lo, hi = possible[pi]
                    possible_rx.add(lo, hi)
                    pi += 1
                while ci < len(confirmed) and confirmed[ci][0] + latest < stamp:
                    _, lo, hi = confirmed[ci]
                    covered_at_rx.add(lo, hi)
                    ci += 1
            counts, independent = Counter(), Counter()
            has_unbracketed_segment = False
            for lo, hi, first_stamp, inferred in earlier:
                repeated_bytes += hi - lo
                independent["overlapping_out_of_order_data"] += out_of_order.overlap(lo, hi)
                independent["overlapping_dsack_report"] += dsacks.overlap(lo, hi)
                if packet.inferred_length or inferred or first_stamp == stamp:
                    counts[keys[3]] += hi - lo
                    continue
                used = Intervals()
                counts[keys[0]] += count_unclassified(local_ack, used, lo, hi)
                if offset:
                    counts[keys[1]] += count_unclassified(covered_at_rx, used, lo, hi)
                    begin, end = receiver.capture_span
                    bracketed = begin + latest <= first_stamp and end + soonest >= stamp
                    if bracketed and used.size() < hi - lo and possible_rx.overlap(lo, hi) < hi - lo:
                        left_index = bisect_right(gap_times, first_stamp - soonest)
                        right_index = bisect_left(gap_times, stamp - latest)
                        earlier_gap = Intervals()
                        for index in range(left_index, right_index):
                            _, left, right = gaps[index]
                            earlier_gap.add_missing_from(possible_rx, max(lo, left), min(hi, right))
                        counts[keys[2]] += count_unclassified(earlier_gap, used, lo, hi)
                    elif not bracketed:
                        has_unbracketed_segment = True
                counts[keys[3]] += hi - lo - used.size()
            repeated_count += 1
            unbracketed += has_unbracketed_segment
            for ledger, data in ((classes, counts), (cross_checks, independent)):
                for key, count in data.items():
                    ledger[key]["bytes"] += count
                    ledger[key]["observations_touching"] += bool(count)
        for cum, sacks, _ in reports:
            local_ack.add(0, cum)
            for lo, hi in sacks:
                local_ack.add(lo, hi)
    return {
        "cross_capture_timing": "conditional_handshake_bound" if offset else "unavailable",
        "repeated_observations": repeated_count, "repeated_bytes": repeated_bytes,
        "repeat_observations_without_bracketed_receiver_window": unbracketed if offset else None,
        "classes": classes, "receiver_cross_checks": cross_checks,
    }


def compare_flow(windows_flow, server_flow, windows, server, ordinal):
    directions = {}
    clock_status, bounds = clock_bounds(windows, server)
    displayed_bounds = [value / 1e6 for value in bounds] if bounds else None
    for direction, initial, source, receive in ((CLIENT, windows.client_isn, windows_flow, server_flow),
                                                 (SERVER, windows.server_isn, server_flow, windows_flow)):
        base = (initial + 1) % MODULUS
        sent, observations, _ = inspect_direction(source.packets, direction, base)
        received, receptions, reports = inspect_direction(receive.packets, direction, base)
        shared = sum(received.overlap(lo, hi) for lo, hi in sent.ranges)
        offset = (-bounds[1], -bounds[0]) if bounds and direction == CLIENT else bounds
        directions[direction] = dict(sender=observations, receiver=receptions, receiver_reports=reports,
                                     captured_payload_overlap_bytes=shared,
                                     sender_only_captured_bytes=sent.size() - shared,
                                     receiver_only_captured_bytes=received.size() - shared,
                                     repeat_evidence=repeat_evidence(source, receive, direction, base, offset))
    return dict(endpoint=windows_flow.endpoint, pair=ordinal, client_port_differs=windows.client_port != server.client_port,
                explicit_observation_copies={"windows": windows_flow.copies, "server": server_flow.copies},
                clock={"status": clock_status, "server_clock_minus_windows_clock_ms": displayed_bounds}, directions=directions)


def index_flows(captures):
    candidates = defaultdict(list)
    unpaired = Counter()
    for capture in captures:
        for flow in capture.flows:
            handshake, reason = find_handshake(flow)
            if handshake:
                candidates[(flow.endpoint, handshake.service_port, handshake.client_isn, handshake.server_isn)].append((flow, handshake))
            else:
                unpaired[reason] += 1
    return candidates, unpaired


def summarize_repeats(pairs):
    summary = defaultdict(dict)
    for pair in pairs:
        for direction, detail in pair["directions"].items():
            evidence = detail["repeat_evidence"]
            totals = summary[pair["endpoint"]].setdefault(direction, {
                "matched_flows": 0, "flows_with_conditional_clock_bounds": 0, "repeated_observations": 0,
                "repeated_bytes": 0, "classes": {}, "receiver_cross_checks": {},
            })
            totals["matched_flows"] += 1
            totals["flows_with_conditional_clock_bounds"] += evidence["cross_capture_timing"] != "unavailable"
            for field in ("repeated_observations", "repeated_bytes"):
                totals[field] += evidence[field]
            for ledger in ("classes", "receiver_cross_checks"):
                for name, measures in evidence[ledger].items():
                    destination = totals[ledger].setdefault(name, {"observations_touching": 0, "bytes": 0})
                    for key, value in measures.items():
                        destination[key] += value
    return dict(summary)


def analyze(windows, servers):
    clients, unpaired_windows = index_flows([windows])
    peers, unpaired_servers = index_flows(servers)
    pairs = []
    for key in sorted(clients.keys() | peers.keys()):
        client_matches, server_matches = clients.get(key, []), peers.get(key, [])
        if len(client_matches) == len(server_matches) == 1:
            (wflow, w), (sflow, s) = client_matches[0], server_matches[0]
            pairs.append(compare_flow(wflow, sflow, w, s, len(pairs) + 1))
        else:
            reason = "ambiguous_match" if client_matches and server_matches else "no_cross_capture_match"
            if client_matches:
                unpaired_windows[reason] += len(client_matches)
            if server_matches:
                unpaired_servers[reason] += len(server_matches)
    return {
        "schema_version": 1,
        "capture_health": {"windows": windows.health, "server": [capture.health for capture in servers]},
        "matched_flow_pairs": len(pairs), "pairs": pairs,
        "repeat_evidence_by_endpoint": summarize_repeats(pairs),
        "unpaired": {"windows": dict(unpaired_windows), "server": dict(unpaired_servers)},
        "reading_notes": {
            "matching": "Pairs require a unique endpoint and service port with both handshake sequence origins verified at each capture. Client ports may differ across NAT.",
            "coverage": "Coverage aligns unique TCP payload byte intervals despite offload segmentation. Treat one-sided bytes as capture differences and record-wire-derived payload lengths as estimates.",
            "repeated_intervals": "Repeated sequence intervals record capture observations. Explicitly marked copies of the same packet are counted separately within their capture section. Attributing a retransmission or matching a particular arriving copy requires additional evidence.",
            "receiver_reports": "SACK gap and DSACK are receiver TCP reports. Missing earlier copies in a trace leave the first arrival unobserved. Repeated reports are counted separately from distinct intervals.",
            "earlier_delivery": "Sender ACK or SACK coverage observed strictly before a repeated sequence observation supports earlier reported receiver delivery. Missing earlier reports leave delivery unresolved.",
            "clock": "Conditional bounds require a single comparable SYN and SYN-ACK observation at both ends and nonnegative delays. Packet order evidence uses each capture's local timestamps.",
            "repeat_classes": "Byte counts partition repeated observations. One observation may touch several classes. Cross-capture ordering assumes stable relative clocks within a flow. A gap class requires capture timestamps bracketing the earlier send and repeat, a strictly between SACK gap, and no possibly prior captured receive or delivery report for those bytes.",
            "ack_path_uncertainty": "Receiver data and covering ACK or SACK observed before the repeat, without covering sender-side evidence, is a candidate for ACK-path investigation. Propagation delay, delayed or coalesced ACKs, and incomplete capture remain possible.",
            "receiver_cross_checks": "Receiver out-of-order and DSACK overlap counts can include observations after the repeat. They do not establish the cause of the repeated send or prove a specific copy's arrival.",
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--windows", type=Path, required=True, metavar="CSV")
    parser.add_argument("--server", type=Path, action="append", required=True, metavar="CSV", help="Repeat for another VPS capture")
    args = parser.parse_args()
    try:
        with args.windows.open(encoding="utf-8-sig", newline="") as source:
            windows = parse_csv(source, "windows")
        servers = []
        for path in args.server:
            with path.open(encoding="utf-8-sig", newline="") as source:
                servers.append(parse_csv(source, "server"))
    except (OSError, UnicodeError, csv.Error, ValueError):
        parser.error("an input could not be read as an R04 header CSV")
    print(json.dumps(analyze(windows, servers), indent=2))


if __name__ == "__main__":
    main()
