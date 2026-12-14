# 允许局域网/USB 直连访问 wxAi（需要管理员 PowerShell）
# 用法：右键“以管理员身份运行 PowerShell”，执行：
#   powershell -ExecutionPolicy Bypass -File scripts\allow-lan-firewall.ps1

$ErrorActionPreference = "Stop"

function Ensure-Rule($name, $protocol, $port) {
    $existing = Get-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue
    if ($existing) {
        Write-Host "已存在：$name"
        return
    }
    New-NetFirewallRule `
        -DisplayName $name `
        -Direction Inbound `
        -Action Allow `
        -Protocol $protocol `
        -LocalPort $port `
        -Profile Any | Out-Null
    Write-Host "已添加：$name ($protocol/$port)"
}

Ensure-Rule "wxAi LAN 8000" TCP 8000
Ensure-Rule "wxAi LAN 5173" TCP 5173
Ensure-Rule "wxAi Discovery" UDP 47823

Write-Host "完成。iPhone USB 直连时 PC 地址通常是 172.20.10.2。"
