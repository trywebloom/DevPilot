Set-Location $PSScriptRoot
if (-not (Test-Path .venv)) { py -m venv .venv }
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -q -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host "Add your API key and model to .env, then run again."; exit }
$port = 8000
while (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) { $port++ }
Start-Job { param($p) Start-Sleep 3; Start-Process "http://127.0.0.1:$p" } -ArgumentList $port | Out-Null
& $python -m uvicorn app:app --host 127.0.0.1 --port $port
