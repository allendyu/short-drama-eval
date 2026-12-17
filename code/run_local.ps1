$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$py = if ($env:V4_PYTHON) { $env:V4_PYTHON } else { "python" }
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
if (-not $env:HF_ENDPOINT) { $env:HF_ENDPOINT = "https://hf-mirror.com" }

# 寻找 ffmpeg：优先 PATH，其次 WinGet 安装目录
if (-not $env:FFMPEG_BIN) {
    $cmd = Get-Command ffmpeg -ErrorAction SilentlyContinue
    if ($cmd) {
        $env:FFMPEG_BIN = $cmd.Source
    } else {
        $ff = Get-ChildItem (Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages") -Recurse -Filter "ffmpeg.exe" -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
        if ($ff) { $env:FFMPEG_BIN = $ff }
    }
}

# 数据/模型默认位于仓库根目录；可用 V4_BASE / V4_DATA / V4_MODELS 覆盖
if (-not $env:V4_BASE) { $env:V4_BASE = $repo }
if (-not $env:V4_OUT) { $env:V4_OUT = Join-Path $repo "scores_v4.json" }

Write-Host "repo  : $repo"
Write-Host "python: $py"
Write-Host "ffmpeg: $env:FFMPEG_BIN"
Write-Host "base  : $env:V4_BASE"
& $py (Join-Path $repo "code\v4_score.py")
