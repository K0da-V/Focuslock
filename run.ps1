# Inicia o FocusLock (backend + janela da interface)
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host "Python nao encontrado no PATH. Instale em python.org e rode novamente." -ForegroundColor Red
    exit 1
}

python -c "import psutil" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Instalando dependencia psutil..." -ForegroundColor Yellow
    python -m pip install --quiet psutil
}

python "$PSScriptRoot\focuslock.py" @args
