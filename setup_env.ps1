# 一键创建/修复虚拟环境
#   .\setup_env.ps1
# 会用本机已有的 Python 建 .venv 并装依赖；pip 不通时自动退回离线下载 wheel。

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$candidates = @(
    'E:\Program Files\Python\python.exe',
    "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
    'C:\Python312\python.exe'
)
$py = $null
foreach ($c in $candidates) {
    if (Test-Path $c) { $py = $c; break }
}
if (-not $py) {
    # 退而求其次：找 PATH 里能真正执行的 python
    foreach ($name in @('python', 'python3')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd -and (Test-Path $cmd.Source) -and $cmd.Source -notlike '*WindowsApps*') { $py = $cmd.Source; break }
    }
}
if (-not $py) {
    Write-Host "没找到可用的 Python。请先装 Python 3.10+（勾选 Add to PATH），或改本脚本的 candidates 列表。" -ForegroundColor Red
    exit 1
}
Write-Host "使用解释器: $py" -ForegroundColor Cyan

if (-not (Test-Path '.venv\Scripts\python.exe')) {
    & $py -m venv .venv
}
$vpy = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'

Write-Host "安装依赖（numpy / opencv-python / pyserial / pillow）..." -ForegroundColor Cyan
& $vpy -m pip install --disable-pip-version-check -q numpy opencv-python pyserial pillow 2>&1 | Select-Object -Last 5
$ok = $LASTEXITCODE -eq 0

if (-not $ok) {
    Write-Host "pip 失败，改用离线下载 wheel 的方式（不依赖 pip）" -ForegroundColor Yellow
    & $py tools\fetch_deps.py --target '.venv\Lib\site-packages' numpy opencv-python pyserial pillow
}

& $vpy -c "import cv2, numpy, serial; print('cv2', cv2.__version__, '| numpy', numpy.__version__)"
if ($LASTEXITCODE -ne 0) {
    Write-Host "依赖仍不可用，请把上面的报错发给我。" -ForegroundColor Red
    exit 1
}
Write-Host "环境就绪。下一步： .\run.ps1 scripts\selftest.py" -ForegroundColor Green