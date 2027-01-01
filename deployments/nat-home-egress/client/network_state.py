"""On-demand Windows observation for the existing switch card. No addresses enter reports or drafts."""

import json
import os
import re
import secrets

import native_tun
import sources
from common import Refused

GROUPS = {
    "adapters": "网卡", "interfaces": "接口", "addresses": "地址", "routes": "路由",
    "dns": "DNS", "proxy": "代理", "firewall": "防火墙配置", "services": "防护服务",
}
_KEY = secrets.token_hex(32)

# Adapted from #31 lab28/observe28.ps1. Never evaluate a PAC, activate a device, or start a core.
# Each comparison token is keyed for this session. The only raw prefixes are for xray_tun, to
# distinguish a pair of /1 entries from incomplete coverage. Discard them immediately in parse().
QUERY = r"""
$ProgressPreference = 'SilentlyContinue'
$WarningPreference = 'SilentlyContinue'
$key = [Text.Encoding]::ASCII.GetBytes($env:P3_COMPARE)
$hash = [Security.Cryptography.HMACSHA256]::new($key)
function Get-StateToken([object[]]$Rows) {
    $values = @($Rows | ForEach-Object { ConvertTo-Json -InputObject $_ -Depth 6 -Compress } | Sort-Object)
    if (!$values.Count) {throw 'Incomplete table'}
    $bytes = [Text.Encoding]::UTF8.GetBytes([string]::Join([char]10, $values))
    return [BitConverter]::ToString($hash.ComputeHash($bytes)).Replace('-', '')
}
try {
    $adapters = @(Get-NetAdapter -IncludeHidden | Select-Object InterfaceGuid,Name,ifIndex,Status,AdminStatus,InterfaceDescription)
    $ipif = @(Get-NetIPInterface | Select-Object InterfaceIndex,AddressFamily,ConnectionState,Dhcp,NlMtu,InterfaceMetric,AutomaticMetric,Forwarding)
    $ip = @(Get-NetIPAddress | Select-Object InterfaceIndex,AddressFamily,IPAddress,PrefixLength,SkipAsSource)
    $routes = @(Get-NetRoute -PolicyStore ActiveStore | Select-Object InterfaceIndex,InterfaceAlias,AddressFamily,DestinationPrefix,NextHop,RouteMetric,Protocol,State)
    $resolvers = @(Get-DnsClientServerAddress | Select-Object InterfaceIndex,AddressFamily,ServerAddresses)
    $suffix = @(Get-DnsClient | Select-Object InterfaceIndex,ConnectionSpecificSuffix,RegisterThisConnectionsAddress)
    $inet = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
    $user = Get-ItemProperty -LiteralPath $inet | Select-Object ProxyEnable,ProxyServer,ProxyOverride,AutoConfigURL,AutoDetect
    $winhttp = (& "$env:SystemRoot\System32\netsh.exe" winhttp show proxy | Out-String)
    if ($LASTEXITCODE -ne 0 -or !$winhttp.Trim() -or !$suffix.Count -or !$resolvers.Count) {throw 'Incomplete read'}
    $profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore | Select-Object Name,Enabled,DefaultInboundAction,DefaultOutboundAction,AllowLocalFirewallRules)
    $services = @(Get-Service -Name BFE,MpsSvc | Select-Object Name,Status,StartType)
    if ($profiles.Count -ne 3 -or $services.Count -ne 2) {throw 'Incomplete protection view'}
    $proc = @(Get-Process | Where-Object { $_.ProcessName -in @('v2rayN','xray','sing-box','sing-box-client') })
    $cards = @($adapters | Where-Object { $_.Name -eq 'xray_tun' })
    $paths = @($routes | Where-Object { $_.InterfaceAlias -eq 'xray_tun' -or $_.InterfaceIndex -in @($cards.ifIndex) })
    if (@($paths | Where-Object { $_.InterfaceIndex -notin @($cards.ifIndex) -or $_.State -eq 'Dead' }).Count) {
        throw 'Route ownership uncertain'
    }
    $view = [ordered]@{
        devices = $cards.Count
        up = @($cards | Where-Object { $_.Status -eq 'Up' }).Count
        prefixes = @($paths | ForEach-Object { [string]$_.DestinationPrefix })
        clients = @($proc | Where-Object { $_.ProcessName -eq 'v2rayN' }).Count
        cores = @($proc | Where-Object { $_.ProcessName -eq 'xray' }).Count
        other = @($proc | Where-Object { $_.ProcessName -like 'sing-box*' }).Count
        proxy = [bool]$user.ProxyEnable
        pac = [bool]$user.AutoConfigURL
        protection = (@($services | Where-Object { $_.Status -eq 'Running' }).Count -eq 2)
        compare = [ordered]@{
            adapters = Get-StateToken $adapters
            interfaces = Get-StateToken $ipif
            addresses = Get-StateToken $ip
            routes = Get-StateToken $routes
            dns = Get-StateToken ($resolvers + $suffix)
            proxy = Get-StateToken @($user, $winhttp)
            firewall = Get-StateToken $profiles
            services = Get-StateToken $services
        }
    }
    ConvertTo-Json -InputObject $view -Compress -Depth 4
} finally { $hash.Dispose() }
"""


def parse(raw):
    counts = {"devices", "up", "clients", "cores", "other"}
    flags = {"proxy", "pac", "protection"}
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or data.keys() != counts | flags | {"prefixes", "compare"}:
            return None
        if any(type(data[k]) is not int or data[k] < 0 for k in counts) or data["up"] > data["devices"]:
            return None
        if any(type(data[k]) is not bool for k in flags):
            return None
        tokens = data["compare"]
        if not isinstance(tokens, dict) or tokens.keys() != GROUPS.keys() or any(
            not isinstance(s, str) or not re.fullmatch("[a-fA-F0-9]{64}", s) for s in tokens.values()
        ):
            return None
        data["coverage"] = native_tun.coverage(data.pop("prefixes"))
        if native_tun.UNKNOWN in data["coverage"]:
            return None
        return data
    except (ValueError, TypeError, RecursionError):
        return None


def read():
    if os.name != "nt":
        return None
    try:
        return parse(sources.windows_query(QUERY, "读取系统网络状态", P3_COMPARE=_KEY))
    except (Refused, OSError, KeyError, ValueError):
        return None


def summary(current, stage, need6, baseline):
    """No matching sample, even a clean one, certifies that an unproxied request reached a receiver."""
    if not current:
        return dict(record=False, problem="系统状态未核实。请检查读取权限，暂停试验。",
                    route="未核实 · 收包未验", proxy="未核实", delta="未比较")
    state = current
    v4, v6 = state["coverage"]
    brief = {native_tun.FULL: "完整前缀", native_tun.PARTIAL: "局部", native_tun.NONE: "未见"}
    route = f"IPv4 {brief[v4]} · IPv6 {brief[v6]} · 收包未验"
    proxy = "、".join(k for k, enabled in (("手动代理", state["proxy"]), ("PAC", state["pac"])) if enabled)
    proxy = ("检测到" + proxy if proxy else "未见手动代理或 PAC") + " · 应用可能另有设置"
    problem = ""
    if state["clients"] != 1 or state["cores"] != 1 or state["other"]:
        problem = "客户端或核心数量不符。核对进程归属，勿结束其他程序。"
    elif not state["protection"]:
        problem = "防护服务状态异常，请停止试验并核实。"
    elif stage == "native":
        if state["devices"] != 1 or state["up"] != 1:
            problem = "未核实唯一在用的原生网卡。暂停请求，回普通版检查。"
        elif v4 != native_tun.FULL or (need6 and v6 != native_tun.FULL):
            family = "IPv4" if v4 != native_tun.FULL else "IPv6"
            problem = family + " 系统路由覆盖不全。暂停请求，回普通版检查。"
    elif state["devices"] or (v4, v6) != (native_tun.NONE, native_tun.NONE):
        problem = "仍见同名网卡或路由。暂停请求，确认归属与恢复情况。"
    delta = "本次未记录普通基线"
    if baseline:
        changed = [label for k, label in GROUPS.items() if state["compare"][k] != baseline["compare"][k]]
        delta = "有变化 · " + "、".join(changed) if changed else "所查项目未见变化 · 仍需确认恢复"
        if changed and stage in ("ordinary", "middle") and not problem:
            problem = "普通基线已变化。暂停切换，核实下方差异和退出恢复。"
    return dict(record=stage == "ordinary" and not problem, problem=problem,
                route=route, proxy=proxy, delta=delta)
