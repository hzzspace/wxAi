# 补齐 ESP-IDF 子模块（gitee 镜像缺蓝牙库）+ 安装工具链
#
# 只跑一次。失败重跑会从断点继续。
# 说明：gitee 仓库的 .gitmodules 用相对路径，会解析回 gitee；
# 这里把 origin 切到 GitHub 再 sync，且跳过本项目不需要的蓝牙/Thread 子模块。

$ErrorActionPreference = "Stop"
$env:IDF_TOOLS_PATH = "F:\esp-tools"
$idf = "F:\esp-idf"

Write-Host "[1/3] origin 切到 GitHub 并同步子模块地址" -ForegroundColor Cyan
git -C $idf remote set-url origin https://github.com/espressif/esp-idf.git
git -C $idf submodule sync --recursive

Write-Host "[2/3] 拉取子模块（跳过 bt / openthread）" -ForegroundColor Cyan
$paths = @(
    "components/bootloader/subproject/components/micro-ecc/micro-ecc",
    "components/cmock/CMock",
    "components/esp_coex/lib",
    "components/esp_phy/lib",
    "components/esp_wifi/lib",
    "components/heap/tlsf",
    "components/json/cJSON",
    "components/lwip/lwip",
    "components/mbedtls/mbedtls",
    "components/mqtt/esp-mqtt",
    "components/protobuf-c/protobuf-c",
    "components/spiffs/spiffs",
    "components/unity/unity"
)
git -C $idf submodule update --init --recursive -j 4 -- $paths

Write-Host "[3/3] 安装 esp32s3 工具链" -ForegroundColor Cyan
Push-Location $idf
try {
    .\install.ps1 esp32s3
    Write-Host "完成。下一步：.\scripts\hw-bringup.ps1 -Port COM5" -ForegroundColor Green
} finally {
    Pop-Location
}
