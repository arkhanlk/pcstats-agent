$ErrorActionPreference = "Stop"

$AppRoot = Split-Path -Parent $PSScriptRoot
$WorkspaceRoot = Split-Path -Parent $AppRoot
$TargetExe = Join-Path $WorkspaceRoot "PCStatsAgent_Main.exe"

$Python = Join-Path $AppRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    $Python = "python"
}

$TempDist = Join-Path $PSScriptRoot "dist"

Push-Location $PSScriptRoot
try {
    & $Python -m PyInstaller `
        --noconfirm `
        --clean `
        --onefile `
        --noconsole `
        --name PCStatsAgent `
        --icon pcstats.ico `
        --version-file version_info.txt `
        --distpath $TempDist `
        --paths $PSScriptRoot `
        --hidden-import pystray._win32 `
        --hidden-import pynvml `
        --hidden-import cpu_sensors `
        --hidden-import system_cleaner `
        --hidden-import hardware_health `
        pcstats_tray.py

    $BuiltExe = Join-Path $TempDist "PCStatsAgent.exe"
    try {
        Copy-Item $BuiltExe $TargetExe -Force
        $Hash = (Get-FileHash -Path $TargetExe -Algorithm SHA256).Hash.ToLower()
        $HashFile = "$TargetExe.sha256"
        Set-Content -Path $HashFile -Value "$Hash  PCStatsAgent_Main.exe" -Encoding ascii -NoNewline
        Write-Host ""
        Write-Host "Build concluido! Executavel mais recente salvo em:" -ForegroundColor Green
        Write-Host $TargetExe
        Write-Host "Checksum SHA-256 salvo em: $HashFile" -ForegroundColor Cyan
        Write-Host "SHA-256: $Hash" -ForegroundColor Cyan
    }
    catch {
        $AltExe = Join-Path $WorkspaceRoot "PCStatsAgent_Main_NEW.exe"
        Copy-Item $BuiltExe $AltExe -Force
        Write-Host ""
        Write-Host "PCStatsAgent_Main.exe estava em uso (travado pelo Windows)." -ForegroundColor Yellow
        Write-Host "Novo executavel salvo em: $AltExe" -ForegroundColor Yellow
        Write-Host "Feche o agente antigo na bandeja e renomeie para PCStatsAgent_Main.exe." -ForegroundColor Yellow
    }
}
finally {
    Pop-Location
}
