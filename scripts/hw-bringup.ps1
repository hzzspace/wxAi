# wxAi 硬件上机脚本（Windows PowerShell）
#
# 作用：找到 ESP-IDF → 编译固件 → 烧录 → 打开串口监视。
#
# 用法：
#   .\scripts\hw-bringup.ps1                 # 自动找串口，编译并烧录
#   .\scripts\hw-bringup.ps1 -Port COM5      # 指定串口
#   .\scripts\hw-bringup.ps1 -BuildOnly      # 只编译，不烧录
#   .\scripts\hw-bringup.ps1 -IdfPath C:\Espressif\frameworks\esp-idf-v5.4
#
# 前置：
#   1. 已安装 ESP-IDF 5.1+（官方 installer 或 git clone + install.ps1）
#   2. ESP32-S3 用「数据线」连接，且插在 USB-OTG 口（不是只供电的口）
#   3. 设备管理器中能看到 COMx（CH340/CP210x）或 USB JTAG/serial debug unit

param(
    [string]$Port = "",
    [string]$IdfPath = $env:IDF_PATH,
    [string]$Ssid = "",
    [string]$WifiPassword = "",
    [string]$Token = "",
    [switch]$BuildOnly
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$env:IDF_TOOLS_PATH = if ($env:IDF_TOOLS_PATH) { $env:IDF_TOOLS_PATH } else { "F:\esp-tools" }

if (-not $IdfPath) {
    $candidates = @(
        "F:\esp-idf",
        "C:\Espressif\frameworks\esp-idf-v5.5",
        "C:\Espressif\frameworks\esp-idf-v5.4",
        "C:\Espressif\frameworks\esp-idf-v5.3",
        "$env:USERPROFILE\esp\esp-idf",
        "D:\Espressif\frameworks\esp-idf"
    )
    $candidates += Get-ChildItem "C:\Espressif\frameworks" -Directory -Filter "esp-idf-*" -ErrorAction SilentlyContinue |
        ForEach-Object { $_.FullName }
    $IdfPath = $candidates | Where-Object { $_ -and (Test-Path (Join-Path $_ "export.ps1")) } |
        Select-Object -First 1
}

if (-not $IdfPath) {
    throw "未找到 ESP-IDF。请安装 ESP-IDF 5.1+，或传入 -IdfPath <esp-idf 目录>。"
}

Write-Host "ESP-IDF: $IdfPath" -ForegroundColor Cyan

# 参数缺省时从环境变量/本地 config.json 读取，避免把 WiFi 密码写进命令行历史
if (-not $Ssid) { $Ssid = $env:WXAI_WIFI_SSID }
if (-not $WifiPassword) { $WifiPassword = $env:WXAI_WIFI_PASSWORD }
if (-not $Token) {
    $cfgPath = Join-Path $root "agent-pc\config.json"
    if (Test-Path $cfgPath) {
        try { $Token = (Get-Content $cfgPath -Raw -Encoding UTF8 | ConvertFrom-Json).esp32_token } catch { }
    }
}

. (Join-Path $IdfPath "export.ps1")

Set-Location (Join-Path $root "firmware\esp32s3")
idf.py set-target esp32s3

if ($Ssid) {
    # 把 WiFi/令牌写进本地 sdkconfig（已被 .gitignore 忽略）。
    # 用 .NET AppendAllText，避免 PowerShell 5.1 的 Add-Content -Encoding UTF8 在文件中间插入 BOM。
    $q = { param($v) (ConvertTo-Json -InputObject $v -Compress) }
    $lines = @(
        "CONFIG_WXAI_WIFI_SSID=$(& $q $Ssid)",
        "CONFIG_WXAI_WIFI_PASSWORD=$(& $q $WifiPassword)"
    )
    if ($Token) {
        $lines += "CONFIG_WXAI_TOKEN=$(& $q $Token)"
    }
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::AppendAllText(
        (Join-Path (Get-Location) "sdkconfig"),
        ("`r`n" + ($lines -join "`r`n") + "`r`n"),
        $enc
    )
    Write-Host "已写入 WiFi/令牌配置（本地 sdkconfig）" -ForegroundColor Yellow
}

idf.py build

if ($BuildOnly) {
    Write-Host "编译完成（未烧录）。" -ForegroundColor Green
    exit 0
}

if (-not $Port) {
    $ports = [System.IO.Ports.SerialPort]::GetPortNames()
    if (-not $ports) {
        throw "未发现串口。检查数据线、USB 口，或安装 CH340/CP210x 驱动后重试。"
    }
    $Port = $ports[0]
    Write-Host "自动选择串口: $Port（可用 -Port 覆盖）" -ForegroundColor Yellow
}

Write-Host "烧录到 $Port …" -ForegroundColor Cyan
idf.py -p $Port flash monitor
