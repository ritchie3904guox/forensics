param(
    [string]$VmAddress = "192.168.56.10",
    [int]$HttpPort = 80,
    [string]$BaseUrl = ""
)

$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($BaseUrl)) {
    $portSuffix = if ($HttpPort -eq 80) { "" } else { ":$HttpPort" }
    $BaseUrl = "http://experimentops.local$portSuffix"
}

function Test-TcpPort {
    param(
        [string]$Address,
        [int]$Port,
        [int]$TimeoutMs = 1200
    )

    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        $task = $client.ConnectAsync($Address, $Port)
        return $task.Wait($TimeoutMs) -and $client.Connected
    }
    catch {
        return $false
    }
    finally {
        $client.Dispose()
    }
}

$sshOpen = Test-TcpPort -Address $VmAddress -Port 22
$httpOpen = Test-TcpPort -Address $VmAddress -Port $HttpPort
if (-not $sshOpen) { throw "SSH port 22 is not reachable on $VmAddress" }
if (-not $httpOpen) { throw "HTTP port $HttpPort is not reachable on $VmAddress" }

$unexpectedOpenPorts = @()
foreach ($port in @(3306, 6379, 9000, 6333)) {
    if (Test-TcpPort -Address $VmAddress -Port $port) {
        $unexpectedOpenPorts += $port
    }
}
if ($unexpectedOpenPorts.Count -gt 0) {
    throw "Middleware ports are exposed to the host: $($unexpectedOpenPorts -join ', ')"
}

$health = Invoke-RestMethod -Uri "$BaseUrl/healthz" -TimeoutSec 5
$ready = Invoke-RestMethod -Uri "$BaseUrl/readyz" -TimeoutSec 5
if ($health.status -ne "ok") { throw "Liveness check failed" }
if ($ready.status -ne "ready") { throw "Readiness check failed" }
if ($ready.checks.database -ne "ready") { throw "Database readiness failed" }
if ($ready.checks.queue -ne "ready") { throw "Redis readiness failed" }

[pscustomobject]@{
    VmAddress = $VmAddress
    HttpPort = $HttpPort
    BaseUrl = $BaseUrl
    SshReachable = $sshOpen
    HttpReachable = $httpOpen
    MiddlewarePortsClosed = $true
    Health = $health.status
    Readiness = $ready.status
    Database = $ready.checks.database
    Queue = $ready.checks.queue
}
