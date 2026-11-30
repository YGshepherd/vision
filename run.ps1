# 用项目自带的虚拟环境跑脚本，避免用错解释器
#   .\run.ps1 scripts\run_camera.py --index 0
#   .\run.ps1 scripts\selftest.py
param([Parameter(ValueFromRemainingArguments = $true)][string[]]$Args)

$venv = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $venv)) {
    Write-Host "找不到 .venv，先运行： .\setup_env.ps1" -ForegroundColor Yellow
    exit 1
}
if ($Args.Count -eq 0) {
    Write-Host "用法: .\run.ps1 scripts\run_camera.py --index 0" -ForegroundColor Yellow
    exit 1
}
& $venv @Args
exit $LASTEXITCODE