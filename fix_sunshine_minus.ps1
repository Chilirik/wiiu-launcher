# -*- coding: utf-8 -*-
# Исправляет Sunshine: кнопка Minus/BACK на Switch больше не эмулирует Home/Guide.
# Запускать с правами администратора (см. fix_sunshine_minus.bat).
$ErrorActionPreference = 'Stop'
$conf = 'C:\Program Files\Sunshine\config\sunshine.conf'
$svcName = 'SunshineService'

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    Write-Host 'Нужны права администратора. Запустите fix_sunshine_minus.bat (двойным кликом).'
    exit 1
}
if (-not (Test-Path -LiteralPath $conf)) {
    Write-Host "Не найден конфиг Sunshine: $conf"
    exit 1
}

Copy-Item -LiteralPath $conf -Destination "$conf.bak" -Force
$lines = @(Get-Content -LiteralPath $conf -Encoding UTF8)
$found = $false
for ($i = 0; $i -lt $lines.Count; $i++) {
    if ($lines[$i] -match '^\s*back_button_timeout\s*=') {
        $lines[$i] = 'back_button_timeout = -1'
        $found = $true
    }
}
if (-not $found) { $lines += 'back_button_timeout = -1' }
[IO.File]::WriteAllLines($conf, $lines, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "Готово: back_button_timeout = -1 (резервная копия: $conf.bak)"

try {
    Restart-Service -Name $svcName -Force
    Start-Sleep -Seconds 2
    $svc = Get-Service -Name $svcName
    Write-Host "Служба ${svcName}: $($svc.Status)"
} catch {
    Write-Host "Не удалось перезапустить службу ${svcName}: $($_.Exception.Message)"
}
