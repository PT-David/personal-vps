"""Cases for the original, unmodified ServiceLib implementation at 7.25.6."""

from itertools import product
import json
from pathlib import Path


def cases():
    for lane, mask in product(range(3), range(512)):
        local, sniff, route, fake, enabled6, system6, strict, companion, tun = (
            bool(mask & (1 << i)) for i in range(9)
        )
        item = dict(
            Protocol="socks",
            LocalPort=20808,
            AllowLANConn=lane > 0,
            NewPort4LAN=lane == 2,
            UdpEnabled=not route,
            SecondLocalPortEnabled=local,
            SniffingEnabled=sniff,
            RouteOnly=route,
            DestOverride=["tls", "http"] if not local else ["http", "tls", "quic"],
        )
        if lane == 2 and sniff:
            item.update(User="synthetic", Pass="fixture-only")
        mode = dict(
            EnableTun=tun,
            StrictRoute=strict,
            Mtu=1400,
            EnableIPv6Address=enabled6,
            EnableLegacyProtect=False,
            AutoRoute=True,
        )
        if route:
            mode.update(IPv4Address="172.31.0.1/30", IPv6Address="fc00::172:31:0:1/126")
        cfg = dict(
            Inbound=[item],
            SimpleDNSItem=dict(FakeIP=fake),
            TunModeItem=mode,
            CoreBasicItem=dict(BindInterface="Fixture NIC" if fake else ""),
            RoutingBasicItem=dict(DomainStrategy="AsIs"),
        )
        yield dict(config=cfg, globalV6=system6, companion=companion)


if __name__ == "__main__":
    Path("cases.json").write_text(json.dumps(list(cases())), encoding="utf8")
