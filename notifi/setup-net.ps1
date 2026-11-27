# NOTIFI — M0 / T07: cho điện thoại gọi được backend trong WSL2.
# Chạy trên WINDOWS (PowerShell Admin):
#   powershell -ExecutionPolicy Bypass -File .\setup-net.ps1
# Quyền: mở Windows Firewall cần quyền Administrator.
#
# Nguyên tắc: Redis KHÔNG đi qua file này — chỉ chuyển cổng 8000 (FastAPI).

param(
    [int]$Port = 8000,
    [string]$RuleName = "Notifi API tcp/$Port",
    [ValidateSet('Auto', 'Docker', 'WSL2')]
    [string]$Mode = 'Auto',
    [string]$Distro = ""
)

$ErrorActionPreference = 'Stop'

# Xác định chế độ chạy backend: Docker Desktop bind sẵn cổng 8000 trên Windows host;
# WSL2 (chạy trực tiếp trong Ubuntu) cần portproxy nếu không bật mirrored mode.
if ($Mode -eq 'Auto') {
    $dockerProc = Get-Process -Name 'com.docker.backend' -ErrorAction SilentlyContinue
    if ($dockerProc) {
        $Mode = 'Docker'
    } else {
        $Mode = 'WSL2'
    }
}

Write-Host "== Chế độ mạng backend: $Mode =="

if ($Mode -eq 'Docker') {
    Write-Host "Docker Desktop đang bind trực tiếp 0.0.0.0:$Port trên Windows — không cần netsh portproxy."
    # Xóa portproxy cũ (nếu có) để tránh đụng cổng với Docker Desktop
    netsh interface portproxy delete v4tov4 listenport=$Port listenaddress=0.0.0.0 2>$null | Out-Null
} else {
    # ── 1. Kiểm tra WSL2 + chế độ mạng ───────────────────────────────────────────
    $wslStatus = wsl -l -v
    Write-Host "== Trạng thái WSL2 =="
    $wslStatus

    if (-not $Distro) {
        $distros = (wsl -l -q) | ForEach-Object { ($_ -replace "`0", "").Trim() } | Where-Object { $_ }
        $Distro = $distros | Where-Object { $_ -match '^Ubuntu' } | Select-Object -First 1
    }

    $wslConfig = Join-Path $env:USERPROFILE ".wslconfig"
    $mirrored = $false
    if (Test-Path $wslConfig) {
        $mirrored = (Select-String -Path $wslConfig -Pattern '^\s*networkingMode\s*=\s*mirrored' -CaseSensitive:$false) -ne $null
    }

    if ($mirrored) {
        # Chế độ mirrored: localhost:port của Windows trỏ thẳng vào WSL2 (giống hệt WSL).
        Write-Host "`n== Chế độ mạng: MIRRORED — không cần portproxy =="
        if ((Get-NetFirewallHyperVVMSetting -Name 'Microsoft-Wsl*').DefaultInboundAction -eq 'Allow') {
            Write-Warning "Hyper-V Firewall của WSL đang Allow mặc định — nên đổi sang Block và thêm rule riêng cho cổng $Port:"
            Write-Warning "  Set-NetFirewallHyperVVMSetting -Name 'MicrosoftWsl*' -DefaultInboundAction Block"
            Write-Warning "  New-NetFirewallHyperVProfile -Name 'NotifiWsl' -DefaultInboundAction Block"
        } else {
            Write-Host "Hyper-V Firewall WSL đã ở chế độ chặn mặc định: OK."
        }
    } else {
        # ── 2. Chế độ NAT (mặc định): portproxy Windows → WSL2 ────────────────────
        Write-Host "`n== Chế độ mạng: NAT — cài portproxy =="
        if ($Distro) {
            Write-Host "Dùng distro WSL2: $Distro"
            $wslIpRaw = wsl -d $Distro -e hostname -I
        } else {
            $wslIpRaw = wsl -e hostname -I
        }
        $wslIp = ($wslIpRaw -replace "`0", "") -split '\s+' | Where-Object { $_ -match '^\d+\.\d+\.\d+\.\d+$' } | Select-Object -First 1
        if (-not $wslIp) { throw "Không lấy được IP WSL2. WSL ($Distro) đã cài và chạy chưa?" }
        Write-Host "IP WSL2 hiện tại: $wslIp (đổi sau mỗi lần khởi động lại — xem docs/env-notes.md)"

        # Dọn listener cũ 0.0.0.0:Port nếu có (ví dụ do doc cũ để lại)
        netsh interface portproxy delete v4tov4 listenport=$Port listenaddress=0.0.0.0 2>$null | Out-Null
        netsh interface portproxy add v4tov4 listenport=$Port listenaddress=0.0.0.0 connectport=$Port connectaddress=$wslIp
        Write-Host "portproxy: 0.0.0.0:$Port -> ${wslIp}:$Port"
        netsh interface portproxy show v4tov4
    }
}

# ── 3. Windows Firewall: chỉ mở cho dải mạng LAN thử nghiệm ──────────────────
$excludePattern = 'vEthernet|WSL|VMware|VMnet|VirtualBox|Host-Only|Hyper-V|Bluetooth|Loopback'
$defaultRoute = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -AddressFamily IPv4 -ErrorAction SilentlyContinue |
    Where-Object { $_.InterfaceAlias -notmatch $excludePattern } |
    Sort-Object RouteMetric, InterfaceMetric |
    Select-Object -First 1

$lan = $null
if ($defaultRoute) {
    $lan = Get-NetIPAddress -AddressFamily IPv4 -InterfaceIndex $defaultRoute.InterfaceIndex -ErrorAction SilentlyContinue |
        Where-Object { $_.AddressState -eq 'Preferred' -and $_.IPAddress -notlike '169.254.*' -and $_.IPAddress -ne '127.0.0.1' } |
        Select-Object -First 1
}
if (-not $lan) {
    $lan = Get-NetIPAddress -AddressFamily IPv4 |
        Where-Object {
            $_.PrefixOrigin -ne 'WellKnown' -and
            $_.AddressState -eq 'Preferred' -and
            $_.InterfaceAlias -notmatch $excludePattern -and
            $_.IPAddress -notlike '169.254.*' -and $_.IPAddress -ne '127.0.0.1'
        } | Select-Object -First 1
}

if (-not $lan) { throw "Không tìm thấy IP LAN của laptop (Wi-Fi/Ethernet đã bật?)." }

# RemoteAddress 'LocalSubnet' = chỉ các máy cùng subnet với laptop.
# (Không dùng 'Any'; nếu muốn siết hơn dùng Get-NetRoute để lấy đúng dải /24.)
Get-NetFirewallRule -DisplayName $RuleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
Get-NetFirewallRule -DisplayName "Notifi API (WSL2) tcp/$Port" -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $RuleName `
    -Direction Inbound -Action Allow -Protocol TCP -LocalPort $Port `
    -RemoteAddress 'LocalSubnet' -Profile Private, Public | Out-Null

Write-Host "`nFirewall rule '$RuleName': TCP $Port, chỉ từ LocalSubnet."
Write-Host "IP laptop cho điện thoại dùng: $($lan.IPAddress)  (mạng $($lan.InterfaceAlias))"
Write-Host "`n== Bước tiếp ==
 1. Chạy backend ($Mode): $(if ($Mode -eq 'Docker') { 'docker compose up -d' } else { 'cd server && uvicorn app.main:app --host 0.0.0.0 --port ' + $Port })
 2. Trên Android Studio Emulator: mở http://10.0.2.2:$Port/docs
    Trên điện thoại thật (cùng Wi-Fi): mở http://$($lan.IPAddress):$Port/docs
 3. Kiểm tra không lộ Redis từ Windows: Test-NetConnection localhost -Port 6379  -> phải FALSE
 Nếu /docs không mở: xem docs/env-notes.md mục 'Chẩn đoán'."
