# wxAi 一键启动 / 停止
#
# 用法：
#   .\scripts\start-all.ps1                 # 启动 后端 / 知识库 / 控制台 / 校准服务
#   .\scripts\start-all.ps1 -WithAgent      # 额外启动 agent-pc（dry-run，需微信已登录并停在固件群）
#   .\scripts\start-all.ps1 -WithAgent -Live# 真正发送（危险，确认校准/白名单/限速后再用）
#   .\scripts\start-all.ps1 -Stop           # 停止本脚本启动的进程
#
# 说明：PID 和日志写到 runtime\，不会重复启动已在监听的服务。

param(
    [switch]$WithAgent,
    [switch]$Live,
    [switch]$Calibrate,
    [switch]$Stop,
    [switch]$Status,
    [ValidateSet("pc", "ios_app")]
    [string]$Device = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$runtime = Join-Path $root "runtime"
$pidFile = Join-Path $runtime "pids.json"
New-Item -ItemType Directory -Force -Path $runtime | Out-Null

$py = "D:\python\python.exe"
if (-not (Test-Path $py)) { $py = (Get-Command python -ErrorAction SilentlyContinue).Source }
if (-not $py) { throw "找不到 python，请修改脚本里的 `$py" }

# 知识库新鲜度：超过 24 小时才强制转人工，避免测试期间全部 handoff
$env:WXAI_FRESHNESS_MINUTES = "1440"
# 生产/自建知识库：不加载内置 Zoho 样例，只用自己的上传文档
$env:WXAI_KB_SAMPLES = "0"
# Zoho 官方文档：启动后自动增量同步（关闭设为 0）
$env:WXAI_WEB_AUTOSYNC = "1"
$env:WXAI_WEB_INTERVAL_HOURS = "24"
$env:WXAI_WEB_PRODUCTS = "desk,crm"
$env:WXAI_WEB_LOCALE = "en"
$env:WXAI_WEB_LIMIT = "300"
# HDMI/UVC 采集：插上 USB HDMI 采集卡后自动作为 iPhone 画面源
$env:WXAI_HDMI_AUTO = "1"
$env:WXAI_HDMI_DEVICE = "iphone12"

function Test-Port([int]$port) {
    return [bool](Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
}

if ($Stop) {
    if (Test-Path $pidFile) {
        $saved = Get-Content $pidFile -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($item in @($saved)) {
            $p = Get-Process -Id $item.pid -ErrorAction SilentlyContinue
            if ($p) {
                # /T 连带子进程（npm -> node），否则控制台会残留
                & taskkill /PID $item.pid /T /F 2>$null | Out-Null
                Write-Host ("停止 {0} (PID {1})" -f $item.name, $item.pid) -ForegroundColor Yellow
            }
        }
        Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
    } else {
        Write-Host "没有找到 runtime\pids.json；可用 Get-NetTCPConnection -LocalPort 8000,8100,5173 查残留进程" -ForegroundColor DarkGray
    }
    exit 0
}

$services = @(
    @{
        name = "orchestrator"; port = 8000; workdir = (Join-Path $root "orchestrator")
        file = $py; args = @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000")
        url = "http://127.0.0.1:8000/api/v1/health"
    },
    @{
        name = "kb"; port = 8100; workdir = (Join-Path $root "kb")
        file = $py; args = @("-m", "uvicorn", "service:app", "--host", "127.0.0.1", "--port", "8100")
        url = "http://127.0.0.1:8100/health"
    },
    @{
        name = "console"; port = 5173; workdir = (Join-Path $root "console")
        file = "cmd.exe"; args = @("/c", "npm.cmd run dev -- --port 5173")
        url = "http://localhost:5173"
    }
)

$started = @()

if ($Status) {
    foreach ($s in $services) {
        try {
            $r = Invoke-WebRequest -Uri $s.url -UseBasicParsing -TimeoutSec 3
            Write-Host ("OK    {0,-14} {1}" -f $s.name, $s.url) -ForegroundColor Green
        } catch {
            Write-Host ("DOWN  {0,-14} {1}" -f $s.name, $s.url) -ForegroundColor Red
        }
    }
    try {
        $a = (Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/accounts" -TimeoutSec 3).data[0]
        $age = 9999
        if ($a.lastSeen) {
            $age = ((Get-Date).ToUniversalTime() - ([datetime]$a.lastSeen).ToUniversalTime()).TotalSeconds
        }
        $agent = if ($age -lt 90) { "在线（{0}，dryRun={1}）" -f $a.status, $a.dryRun } else { "未运行/心跳过期" }
        Write-Host ("agent-pc       {0}" -f $agent) -ForegroundColor Cyan
    } catch {
        Write-Host "agent-pc       状态未知（后端未启动）" -ForegroundColor DarkGray
    }
    exit 0
}

foreach ($s in $services) {
    if (Test-Port $s.port) {
        Write-Host ("{0,-14} 已在运行 :{1}" -f $s.name, $s.port) -ForegroundColor DarkGray
        continue
    }
    $out = Join-Path $runtime ("{0}.out.log" -f $s.name)
    $err = Join-Path $runtime ("{0}.err.log" -f $s.name)
    $p = Start-Process -FilePath $s.file -ArgumentList $s.args -WorkingDirectory $s.workdir `
        -RedirectStandardOutput $out -RedirectStandardError $err -WindowStyle Hidden -PassThru
    $started += @{ name = $s.name; pid = $p.Id; url = $s.url; port = $s.port }
    Write-Host ("{0,-14} 启动中 PID {1}" -f $s.name, $p.Id) -ForegroundColor Cyan
}

if ($Calibrate) { $WithAgent = $true }

if ($WithAgent) {
    if ($Device) { $env:WXAI_DEVICE = $Device }
    $cfg = Join-Path $root "agent-pc\config.json"
    if ($Calibrate) {
        $args = @("-m", "agent.main", "--config", "config.json", "run", "--calibrate")
    } else {
        $args = @("-m", "agent.main", "--config", "config.json")
        if (-not $Live) { $args += "--dry-run" }
        $args += "run"
        if ($Live) { $args += "--live" }
    }
    $out = Join-Path $runtime "agent.out.log"
    $err = Join-Path $runtime "agent.err.log"
    $p = Start-Process -FilePath $py -ArgumentList $args -WorkingDirectory (Join-Path $root "agent-pc") `
        -RedirectStandardOutput $out -RedirectStandardError $err -WindowStyle Hidden -PassThru
    $started += @{ name = "agent"; pid = $p.Id; url = ""; port = 0 }
    Write-Host ("agent-pc      启动中 PID {0}（{1}）" -f $p.Id, $(if ($Calibrate) { "CALIBRATE" } elseif ($Live) { "LIVE" } else { "dry-run" })) -ForegroundColor Cyan
}

if ($started.Count -eq 0) {
    Write-Host "所有服务已在运行。" -ForegroundColor Green
} else {
    # 等健康检查
    foreach ($s in $started) {
        for ($i = 0; $i -lt 20; $i++) {
            Start-Sleep -Milliseconds 500
            if (-not $s.url) { break }
            try {
                $r = Invoke-WebRequest -Uri $s.url -UseBasicParsing -TimeoutSec 2
                if ($r.StatusCode -ge 200 -and $r.StatusCode -lt 500) { break }
            } catch { }
        }
    }
    $started | ConvertTo-Json | Set-Content -Path $pidFile -Encoding UTF8
}

Write-Host ""
Write-Host "控制台   http://localhost:5173" -ForegroundColor Green
Write-Host "校准     http://localhost:5173/devices/iphone12" -ForegroundColor Green
Write-Host "日志     runtime\*.out.log / *.err.log" -ForegroundColor DarkGray
Write-Host "停止     .\scripts\start-all.ps1 -Stop" -ForegroundColor DarkGray
if (-not $WithAgent) {
    Write-Host "微信登录并打开固件群后，再运行：.\scripts\start-all.ps1 -WithAgent" -ForegroundColor Yellow
}
