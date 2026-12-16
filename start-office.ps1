param(
    [string]$Root = "",
    [int]$Port = 4321,
    [int]$UdpPort = 4322,
    [switch]$NoBrowser,
    [switch]$Replace
)

$ErrorActionPreference = "SilentlyContinue"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ServerPy = Join-Path $ScriptDir "server.py"
$HealthUrl = "http://127.0.0.1:$Port/health"
$AppUrl = "http://127.0.0.1:$Port"

function Test-OfficeHealth {
    try {
        $resp = Invoke-RestMethod -Uri $HealthUrl -TimeoutSec 1
        return ($resp -and $resp.status -eq "ok")
    } catch {
        return $false
    }
}

$Running = Test-OfficeHealth
if ($Replace -or -not $Running) {
    $PyCmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
    if (-not $PyCmd) {
        $PyCmd = Get-Command python.exe -ErrorAction SilentlyContinue
    }
    if (-not $PyCmd) {
        Write-Error "Python não encontrado no PATH."
        exit 1
    }

    $ArgList = @("`"$ServerPy`"", "--port", "$Port", "--udp-port", "$UdpPort")
    if ($Replace) {
        $ArgList += "--replace"
    }
    if ($Root -and (Test-Path $Root)) {
        $ArgList += @("--root", "`"$Root`"")
    }

    Start-Process -FilePath $PyCmd.Source -ArgumentList $ArgList -WorkingDirectory $ScriptDir -WindowStyle Hidden

    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Milliseconds 120
        if (Test-OfficeHealth) {
            break
        }
    }
}

if (-not $NoBrowser) {
    $Browsers = @(
        "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
        "$env:LocalAppData\Google\Chrome\Application\chrome.exe"
    )
    $FoundBrowser = $Browsers | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($FoundBrowser) {
        Start-Process -FilePath $FoundBrowser -ArgumentList "--app=$AppUrl"
    } else {
        Start-Process $AppUrl
    }
}
