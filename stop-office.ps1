param(
    [int]$Port = 4321
)

$ErrorActionPreference = "SilentlyContinue"
$Url = "http://127.0.0.1:$Port/shutdown"

try {
    $resp = Invoke-RestMethod -Uri $Url -Method Post -Body "{}" -ContentType "application/json" -TimeoutSec 2
    if ($resp.ok) {
        Write-Output "Konoha Agent Office encerrado na porta $Port."
        exit 0
    }
} catch {
    Write-Output "Nenhum servidor ativo encontrado na porta $Port."
}
