# 安装 ESP-IDF 到 F 盘（C 盘空间不足）
#
# 用法：
#   .\scripts\install-idf.ps1                 # 默认 v5.4.2 + esp32s3
#   .\scripts\install-idf.ps1 -Ref v5.3.3
#
# 说明：
# - 优先用 gitee 镜像（国内快），失败回退 github
# - IDF_TOOLS_PATH 指向 F:\esp-tools，避免占满 C 盘
# - 完成后按提示运行 .\scripts\hw-bringup.ps1

param(
    [string]$Ref = "v5.4.2",
    [string]$Root = "F:\esp-idf",
    [string]$Tools = "F:\esp-tools"
)

$ErrorActionPreference = "Stop"

if (Test-Path (Join-Path $Root "export.ps1")) {
    Write-Host "已存在 ESP-IDF: $Root（跳过克隆）" -ForegroundColor Yellow
} else {
    $mirrors = @(
        "https://gitee.com/EspressifSystems/esp-idf.git",
        "https://github.com/espressif/esp-idf.git"
    )
    $cloned = $false
    foreach ($url in $mirrors) {
        try {
            Write-Host "克隆 $url ($Ref) → $Root" -ForegroundColor Cyan
            git clone --depth 1 --branch $Ref --recursive $url $Root
            if (Test-Path (Join-Path $Root "export.ps1")) { $cloned = $true; break }
        } catch {
            Write-Host "失败：$($_.Exception.Message)" -ForegroundColor DarkYellow
            if (Test-Path $Root) { Remove-Item $Root -Recurse -Force -ErrorAction SilentlyContinue }
        }
    }
    if (-not $cloned) { throw "ESP-IDF 克隆失败，请检查网络或手动下载。" }
}

$env:IDF_TOOLS_PATH = $Tools
Write-Host "IDF_TOOLS_PATH=$Tools" -ForegroundColor Cyan
Push-Location $Root
try {
    .\install.ps1 esp32s3
    Write-Host "ESP-IDF 安装完成。" -ForegroundColor Green
} finally {
    Pop-Location
}
