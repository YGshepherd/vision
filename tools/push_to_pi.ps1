# 把工程推到香橙派（只传代码，不传 Windows 的 .venv/.pydeps）
#
#   .\tools\push_to_pi.ps1 -PiAddr 192.168.1.50
#   .\tools\push_to_pi.ps1 -PiAddr 192.168.1.50 -User orangepi -Dest "~/视觉学习"
#   .\tools\push_to_pi.ps1 -PiAddr 192.168.1.50 -DryRun        # 只打包，看多大
#
# 为什么用 tar 而不是直接 scp -r：
#   .venv 有 2700 多个文件、200 MB，全是 Windows 二进制，传到派上一行都用不了。
#   tar 在打包时就排除掉，比传完再删快得多。
param(
    [Parameter(Mandatory = $true)]
    [string]$PiAddr,

    [string]$User = "orangepi",
    [string]$Dest = "~/vision",
    [switch]$IncludeOut,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$root = Split-Path $PSScriptRoot -Parent
$stamp = [guid]::NewGuid().ToString("N").Substring(0, 8)
$archive = Join-Path $env:TEMP ("vision_push_$stamp.tar.gz")

$excludes = @(
    "--exclude=.venv",
    "--exclude=.pydeps",
    "--exclude=__pycache__",
    "--exclude=*.pyc",
    "--exclude=.git",
    "--exclude=tmp"
)
if (-not $IncludeOut) { $excludes += "--exclude=out" }

foreach ($cmd in @("tar", "scp", "ssh")) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        Write-Error "找不到 $cmd。Windows 10+ 自带 OpenSSH 客户端；没有就装 Git for Windows 或手动拷 U 盘。"
        exit 1
    }
}

Write-Host "打包 $root" -ForegroundColor Cyan
Push-Location $root
try {
    $tarArgs = @("-czf", $archive) + $excludes + @(".")
    & tar @tarArgs
    if ($LASTEXITCODE -ne 0) { throw "tar 打包失败" }
} finally {
    Pop-Location
}

$sizeMB = [math]::Round((Get-Item $archive).Length / 1MB, 2)
Write-Host "打包完成：$sizeMB MB（已排除 .venv/.pydeps/out）" -ForegroundColor Green

if ($DryRun) {
    Write-Host "DryRun：不传输。包在 $archive" -ForegroundColor Yellow
    exit 0
}

$target = "$User@$PiAddr"
Write-Host "上传到 $target ..." -ForegroundColor Cyan
& scp $archive "${target}:/tmp/vision_push.tar.gz"
if ($LASTEXITCODE -ne 0) { throw "scp 失败：检查 IP、用户名、以及派是否开了 ssh（sudo systemctl start ssh）" }

Write-Host "在派上解压到 $Dest ..." -ForegroundColor Cyan
# 注意：远端命令里绝不能把 `~` 用单引号包起来（'~/vision'），否则 shell 不展开，
# 会建出一个名字就叫 `~` 的目录。统一换成远端可展开的 $HOME，并用双引号防空格。
$rd = $Dest -replace '^~', '$HOME'
$remote = 'mkdir -p "' + $rd + '" && tar -xzf /tmp/vision_push.tar.gz -C "' + $rd + '" && ' +
          'rm -f /tmp/vision_push.tar.gz && chmod +x "' + $rd + '/run.sh" "' + $rd + '/setup_env.sh" && ' +
          'echo "解压完成：" && ls -d "' + $rd + '"'
& ssh $target $remote
if ($LASTEXITCODE -ne 0) { throw "远程解压失败" }

# 把只有 Linux 才对的几项顺手改掉，并恢复派上的标定快照。
# config/pi.json 是派自己保留的一份（曝光、fourcc 这些是现场标出来的），
# 推送时绝对不能拿 Windows 的值覆盖它，否则每次推都要重新标曝光。
Write-Host "同步 Linux 侧配置..." -ForegroundColor Cyan
$preset = 'cd "' + $rd + '" && ' +
          'if [ -f config/pi.json ]; then cp config/pi.json config/default.json && echo "[已恢复派上标定 config/pi.json]"; fi && ' +
          'python3 scripts/config_set.py camera.index 0 && ' +
          'python3 scripts/config_set.py camera.backend auto'
& ssh $target $preset
if ($LASTEXITCODE -ne 0) {
    Write-Host "  （跳过：派上还没有 python3，先跑 ./setup_env.sh 再执行一次推送即可）" -ForegroundColor Yellow
}

Remove-Item $archive -ErrorAction SilentlyContinue

Write-Host ""
Write-Host "完成。接着在派上执行：" -ForegroundColor Green
Write-Host "  cd $Dest"
Write-Host "  ./setup_env.sh"
Write-Host "  ./run.sh scripts/check_camera.py --max 3"
Write-Host ""
Write-Host "详细步骤见 docs\香橙派上机清单.md"