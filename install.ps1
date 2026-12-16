param(
    [switch]$SkipShortcut
)

$ErrorActionPreference = "Stop"

$SourceDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RuntimeDir = Join-Path $env:USERPROFILE ".agent-office"
$PluginDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\konoha-agent-office"
$PluginRulesDir = Join-Path $PluginDir "rules"
$PluginScriptsDir = Join-Path $PluginDir "scripts"

Write-Output "Instalando runtime global em: $RuntimeDir"
New-Item -ItemType Directory -Force -Path $RuntimeDir | Out-Null

$CoreFiles = @(
    "server.py",
    "mcp_office.py",
    "hook_office.py",
    "index.html",
    "start-office.ps1",
    "stop-office.ps1",
    "Konoha-Office.vbs"
)

foreach ($f in $CoreFiles) {
    Copy-Item -Path (Join-Path $SourceDir $f) -Destination (Join-Path $RuntimeDir $f) -Force
}

Write-Output "Instalando plugin nativo do Antigravity em: $PluginDir"
New-Item -ItemType Directory -Force -Path $PluginDir | Out-Null
New-Item -ItemType Directory -Force -Path $PluginRulesDir | Out-Null
New-Item -ItemType Directory -Force -Path $PluginScriptsDir | Out-Null

Copy-Item -Path (Join-Path $SourceDir "plugin\plugin.json") -Destination (Join-Path $PluginDir "plugin.json") -Force
Copy-Item -Path (Join-Path $SourceDir "plugin\rules\AGENTS.md") -Destination (Join-Path $PluginRulesDir "AGENTS.md") -Force
Copy-Item -Path (Join-Path $SourceDir "hook_office.py") -Destination (Join-Path $PluginScriptsDir "hook_office.py") -Force
Copy-Item -Path (Join-Path $SourceDir "mcp_office.py") -Destination (Join-Path $PluginScriptsDir "mcp_office.py") -Force

$McpScriptFwd = (Join-Path $RuntimeDir "mcp_office.py").Replace("\", "/")

$HooksJson = @{
    "konoha-office-hooks" = @{
        "SessionStart" = @(
            @{ "type" = "command"; "command" = "python scripts/hook_office.py"; "timeout" = 5 }
        )
        "PreInvocation" = @(
            @{ "type" = "command"; "command" = "python scripts/hook_office.py"; "timeout" = 5 }
        )
        "PostToolUse" = @(
            @{
                "matcher" = "*"
                "hooks" = @(
                    @{ "type" = "command"; "command" = "python scripts/hook_office.py"; "timeout" = 5 }
                )
            }
        )
        "Stop" = @(
            @{ "type" = "command"; "command" = "python scripts/hook_office.py"; "timeout" = 5 }
        )
    }
} | ConvertTo-Json -Depth 8

$McpJson = @{
    "mcpServers" = @{
        "konoha-office" = @{
            "command" = "python"
            "type" = "stdio"
            "args" = @($McpScriptFwd)
        }
    }
} | ConvertTo-Json -Depth 6

$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $PluginDir "hooks.json"), $HooksJson + "`n", $Utf8NoBom)
[System.IO.File]::WriteAllText((Join-Path $PluginDir "mcp_config.json"), $McpJson + "`n", $Utf8NoBom)

if (-not $SkipShortcut) {
    try {
        $DesktopDir = [Environment]::GetFolderPath("Desktop")
        if ($DesktopDir -and (Test-Path $DesktopDir)) {
            $WshShell = New-Object -ComObject WScript.Shell
            $ShortcutPath = Join-Path $DesktopDir "Konoha Agent Office.lnk"
            $Shortcut = $WshShell.CreateShortcut($ShortcutPath)
            $Shortcut.TargetPath = "$env:WINDIR\System32\wscript.exe"
            $Shortcut.Arguments = "`"$(Join-Path $RuntimeDir 'Konoha-Office.vbs')`""
            $Shortcut.WorkingDirectory = $RuntimeDir
            $Shortcut.Description = "Abrir Konoha Agent Office (Modo App)"
            $EdgeIcon = "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe"
            if (Test-Path $EdgeIcon) {
                $Shortcut.IconLocation = "$EdgeIcon,0"
            }
            $Shortcut.Save()
            Write-Output "Atalho criado na Área de Trabalho: $ShortcutPath"
        }
    } catch {
        Write-Warning "Não foi possível criar o atalho na Área de Trabalho: $_"
    }
}

Write-Output "Instalação concluída com sucesso."
