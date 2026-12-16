<#
  Instala o host de Native Messaging do FocusLock para Chrome, Edge e Brave.
  Somente HKCU (usuário atual), sem privilégios administrativos.
  Uso: powershell -ExecutionPolicy Bypass -File install_native_host.ps1 [-PythonExe "C:\...\python.exe"]
#>
param(
    [string]$PythonExe = ""
)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$hostName = "com.focuslock.bridge"

if (-not $PythonExe) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { $PythonExe = $cmd.Source }
}
if (-not $PythonExe -or -not (Test-Path $PythonExe)) {
    Write-Error "python.exe não encontrado. Rode novamente com -PythonExe <caminho>."
}

# Launcher .bat (o Chrome/Edge/Brave chama o caminho do manifesto diretamente)
$bat = Join-Path $here "focuslock_nm.bat"
$batContent = "@echo off`r`n`"$PythonExe`" `"$here\focuslock_nm.py`" %*`r`n"
Set-Content -Path $bat -Value $batContent -Encoding ASCII

# Manifesto do host nativo
$manifest = Join-Path $here "$hostName.json"
$json = @{
    name            = $hostName
    description     = "FocusLock native messaging bridge"
    path            = $bat
    type            = "stdio"
    allowed_origins = @("chrome-extension://pkaagomlabelnepgogdmnkgcgdmpanod/")
} | ConvertTo-Json -Depth 4
Set-Content -Path $manifest -Value $json -Encoding UTF8

# Registro por navegador (usuário atual)
$vendors = @(
    "Software\Google\Chrome\NativeMessagingHosts",
    "Software\Microsoft\Edge\NativeMessagingHosts",
    "Software\BraveSoftware\Brave-Browser\NativeMessagingHosts"
)
foreach ($vendor in $vendors) {
    $key = "HKCU:\$vendor\$hostName"
    New-Item -Path $key -Force | Out-Null
    Set-ItemProperty -Path $key -Name "(Default)" -Value $manifest
    Write-Host "OK: $vendor\$hostName"
}

Write-Host "Host nativo instalado em $manifest"
Write-Host "Agora carregue a extensão em chrome://extensions (modo desenvolvedor)."
