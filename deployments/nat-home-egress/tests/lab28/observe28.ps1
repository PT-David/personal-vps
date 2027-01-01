# Read a limited view of network state. No registry writes, impersonation, or system setters.
# Local comparison only. Never log identifiers, endpoints, proxy URLs, or HMAC keys.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$WarningPreference = 'SilentlyContinue'
if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_OS -ne 'Windows' -or
    $env:LAB28_CONTEXT -ne 'github-hosted' -or !$env:LAB28_NONCE) { throw 'Hosted lab only' }
$key = [Convert]::FromBase64String($env:LAB28_NONCE)
$hmac = [System.Security.Cryptography.HMACSHA256]::new($key)

function Get-StateToken([object[]]$Rows) {
    $values = @($Rows | ForEach-Object { ConvertTo-Json -InputObject $_ -Depth 6 -Compress } | Sort-Object)
    if ($values.Count -eq 0) { throw 'Incomplete read-only view' }
    $data = [Text.Encoding]::UTF8.GetBytes([string]::Join("`n", $values))
    [Convert]::ToBase64String($hmac.ComputeHash($data))
}

try {
    $adapters = @(Get-NetAdapter -IncludeHidden | Select-Object InterfaceGuid, Name, ifIndex, Status, AdminStatus, InterfaceDescription)
    $ipif = @(Get-NetIPInterface | Select-Object InterfaceIndex, AddressFamily, ConnectionState, Dhcp, NlMtu, InterfaceMetric, AutomaticMetric, Forwarding)
    $addresses = @(Get-NetIPAddress | Select-Object InterfaceIndex, AddressFamily, IPAddress, PrefixLength, SkipAsSource)
    $routes = @(Get-NetRoute -PolicyStore ActiveStore | Select-Object InterfaceIndex, AddressFamily, DestinationPrefix, NextHop, RouteMetric, Protocol)
    $resolvers = @(Get-DnsClientServerAddress | Select-Object InterfaceIndex, AddressFamily, ServerAddresses)
    $suffix = @(Get-DnsClient | Select-Object InterfaceIndex, ConnectionSpecificSuffix, RegisterThisConnectionsAddress)
    $inet = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
    $user = Get-ItemProperty -LiteralPath $inet | Select-Object ProxyEnable, ProxyServer, ProxyOverride, AutoConfigURL, AutoDetect
    $connections = Get-ItemProperty -LiteralPath ($inet + '\Connections') -ErrorAction SilentlyContinue
    $winhttp = (& "$env:SystemRoot\System32\netsh.exe" winhttp show proxy | Out-String)
    if (($LASTEXITCODE -ne 0) -or !$winhttp.Trim()) { throw 'Missing WinHTTP view' }
    $proxy = @($user, $winhttp, [Convert]::ToBase64String([byte[]]@($connections.DefaultConnectionSettings | Where-Object { $null -ne $_ })))
    $profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore | Select-Object Name, Enabled, DefaultInboundAction, DefaultOutboundAction, AllowLocalFirewallRules)
    $services = @(Get-Service -Name BFE,MpsSvc | Select-Object Name, Status, StartType)
    if ($profiles.Count -ne 3 -or $services.Count -ne 2) { throw 'Missing firewall view' }
    $proc = @(Get-Process | Where-Object { $_.ProcessName -in @('v2rayN','xray','sing-box','sing-box-client') })
    $admin = ([Security.Principal.WindowsPrincipal]::new([Security.Principal.WindowsIdentity]::GetCurrent())).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    $names = @($adapters | Where-Object { $_.Name -eq 'xray_tun' })
    $state = [ordered]@{
        os = [Environment]::OSVersion.Version.ToString()
        elevated = $admin
        deviceCount = $names.Count
        gui = @($proc | Where-Object { $_.ProcessName -eq 'v2rayN' }).Count
        xray = @($proc | Where-Object { $_.ProcessName -eq 'xray' }).Count
        companion = @($proc | Where-Object { $_.ProcessName -like 'sing-box*' }).Count
        activeInterfaces = @($adapters | Where-Object { $_.Status -eq 'Up' }).Count
        route4 = @($routes | Where-Object { ([string]$_.AddressFamily) -in @('IPv4','2') }).Count
        route6 = @($routes | Where-Object { ([string]$_.AddressFamily) -in @('IPv6','23') }).Count
        firewallProfilesEnabled = @($profiles | Where-Object { ([string]$_.Enabled) -in @('True','1') }).Count
        protectionServicesRunning = @($services | Where-Object { $_.Status -eq 'Running' }).Count
        compare = [ordered]@{
            adapters = Get-StateToken $adapters
            ipInterfaces = Get-StateToken $ipif
            addresses = Get-StateToken $addresses
            routes = Get-StateToken $routes
            dns = Get-StateToken ($resolvers + $suffix)
            proxy = Get-StateToken $proxy
            firewallProfiles = Get-StateToken $profiles
            services = Get-StateToken $services
        }
    }
    if (!$state.activeInterfaces -or !$state.route4) { throw 'Insufficient coverage' }
    ConvertTo-Json -InputObject $state -Compress -Depth 5
}
finally {
    $hmac.Dispose()
}
