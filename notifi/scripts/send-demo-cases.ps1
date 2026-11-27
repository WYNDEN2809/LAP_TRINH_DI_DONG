<#
.SYNOPSIS
    Gửi lần lượt nhiều thông báo demo (từng POST /notifications riêng, đúng phạm vi spec)
    để quan sát đầy đủ các trường hợp: NORMAL -> RETRY_WAIT (lần 1, 2) -> ACCEPTED_BY_FCM / FAILED.

.EXAMPLE
    .\scripts\send-demo-cases.ps1
    .\scripts\send-demo-cases.ps1 -NoWatch
    .\scripts\send-demo-cases.ps1 -IncludeQueuedPause
#>
param(
    [string]$BaseUrl = "http://localhost:8000",
    [string]$DeviceId = "",
    [switch]$IncludeQueuedPause,
    [switch]$NoWatch,
    [int]$WatchTimeoutSec = 45
)

$ErrorActionPreference = "Stop"
$BaseUrl = $BaseUrl.TrimEnd("/")

function Invoke-Utf8JsonPost {
    param(
        [string]$Uri,
        [hashtable]$Payload
    )
    $json = $Payload | ConvertTo-Json -Compress
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($json)
    return Invoke-RestMethod `
        -Uri $Uri `
        -Method Post `
        -ContentType "application/json; charset=utf-8" `
        -Body $bytes `
        -TimeoutSec 10
}

function Resolve-DemoDeviceId {
    param([string]$ExplicitId)
    if (-not [string]::IsNullOrWhiteSpace($ExplicitId)) {
        return $ExplicitId.Trim()
    }

    $repoRoot = Split-Path -Parent $PSScriptRoot
    $envPath = Join-Path $repoRoot "server\.env"
    if (Test-Path $envPath) {
        $line = Get-Content $envPath -Encoding UTF8 |
            Where-Object { $_ -match '^\s*WEB_DEVICE_ID\s*=' } |
            Select-Object -First 1
        if ($line) {
            $val = ($line -split '=', 2)[1].Trim().Trim('"', "'")
            if (-not [string]::IsNullOrWhiteSpace($val)) {
                return $val
            }
        }
    }

    throw "Chưa có DeviceId. Truyền -DeviceId <uuid> hoặc điền WEB_DEVICE_ID trong server\.env."
}

# 1. Kiểm tra API đang chạy
try {
    $health = Invoke-RestMethod -Uri "$BaseUrl/health" -Method Get -TimeoutSec 5
    if ($health.status -ne "ok") {
        throw "Healthcheck trả về bất thường."
    }
} catch {
    throw "Không kết nối được backend tại $BaseUrl. Hãy bật Docker Desktop và chạy: docker compose up -d --build"
}

# 2. Kiểm tra thiết bị demo đang active
$resolvedDeviceId = Resolve-DemoDeviceId -ExplicitId $DeviceId
try {
    $device = Invoke-RestMethod -Uri "$BaseUrl/devices/$resolvedDeviceId" -Method Get -TimeoutSec 5
} catch {
    throw "Không tìm thấy thiết bị $resolvedDeviceId trên backend (hãy mở app Android để đăng ký lại)."
}
if (-not $device.is_active) {
    throw "Thiết bị $resolvedDeviceId đang is_active=false. Hãy mở lại app Android để tự đăng ký lại."
}

Write-Host "== Thiết bị demo: $($device.id) (active=$($device.is_active)) ==" -ForegroundColor Cyan

$stamp = Get-Date -Format "HH:mm:ss"
$createdJobs = @()

if ($IncludeQueuedPause) {
    $repoRoot = Split-Path -Parent $PSScriptRoot
    Write-Host "`n== Tạm dừng notifi-worker 6 giây để tạo job QUEUED (Đang chờ) ==" -ForegroundColor Yellow
    Push-Location $repoRoot
    try {
        docker compose stop worker | Out-Null
        $queuedResp = Invoke-Utf8JsonPost -Uri "$BaseUrl/notifications" -Payload @{
            device_id = $resolvedDeviceId
            title     = "[$stamp] Chờ xử lý trong hàng đợi (QUEUED)"
            body      = "Gửi lúc worker tạm dừng — nằm ở QUEUED trong Redis rồi mới được xử lý khi worker bật lại."
            mode      = "NORMAL"
        }
        Write-Host ("  -> Đã gửi [QUEUED] id={0} status={1}" -f $queuedResp.id, $queuedResp.status)
        $createdJobs += [PSCustomObject]@{
            Label = "QUEUED_DEMO"
            Id    = $queuedResp.id
        }
        Start-Sleep -Seconds 6
    } finally {
        Write-Host "== Bật lại notifi-worker ==" -ForegroundColor Yellow
        docker compose start worker | Out-Null
        Pop-Location
    }
}

$cases = @(
    @{
        Label = "NORMAL"
        Title = "[$stamp] Có bài tập mới (NORMAL)"
        Body  = "Bài tập 1 môn Kiến trúc phần mềm — gửi thành công ngay ở lần thử 1."
        Mode  = "NORMAL"
    },
    @{
        Label = "FAIL_FIRST_TWO"
        Title = "[$stamp] Có bài tập mới (Retry lần 2 -> OK lần 3)"
        Body  = "Bài tập 2 môn Hệ thống phân tán — lỗi 2 lần đầu (chờ 5s, 10s), lần 3 FCM chấp nhận."
        Mode  = "FAIL_FIRST_TWO"
    },
    @{
        Label = "ALWAYS_FAIL"
        Title = "[$stamp] Thông báo lỗi liên tục (FAILED)"
        Body  = "Kịch bản ALWAYS_FAIL — lỗi cả 3 lần thử, dừng hẳn với mã RETRIES_EXHAUSTED."
        Mode  = "ALWAYS_FAIL"
    }
)

foreach ($c in $cases) {
    $resp = Invoke-Utf8JsonPost -Uri "$BaseUrl/notifications" -Payload @{
        device_id = $resolvedDeviceId
        title     = $c.Title
        body      = $c.Body
        mode      = $c.Mode
    }
    Write-Host ("  -> Đã gửi [{0}] id={1} status={2}" -f $c.Label, $resp.id, $resp.status)
    $createdJobs += [PSCustomObject]@{
        Label = $c.Label
        Id    = $resp.id
    }
    Start-Sleep -Milliseconds 300
}

if ($NoWatch) {
    Write-Host "`nĐã gửi $($createdJobs.Count) yêu cầu. Mở http://localhost:8000/ hoặc app Android để theo dõi." -ForegroundColor Green
    exit 0
}

Write-Host "`n== Theo dõi diễn biến (tối đa ${WatchTimeoutSec}s; mở Web http://localhost:8000/ để xem song song) ==" -ForegroundColor Cyan
$deadline = (Get-Date).AddSeconds($WatchTimeoutSec)
$terminalStates = @("ACCEPTED_BY_FCM", "FAILED")

while ((Get-Date) -lt $deadline) {
    $allDone = $true
    $snapshot = @()

    foreach ($job in $createdJobs) {
        $detail = Invoke-RestMethod -Uri "$BaseUrl/notifications/$($job.Id)" -Method Get -TimeoutSec 5
        $errPart = if ($detail.error_code) { " ($($detail.error_code))" } else { "" }
        $retryPart = if ($detail.next_retry_at) { " next=$($detail.next_retry_at)" } else { "" }
        $snapshot += ("{0}: {1}{2} [attempt={3}]{4}" -f $job.Label, $detail.status, $errPart, $detail.attempt_count, $retryPart)
        if ($detail.status -notin $terminalStates) {
            $allDone = $false
        }
    }

    $nowStr = Get-Date -Format "HH:mm:ss"
    Write-Host "[$nowStr] $($snapshot -join ' | ')"
    if ($allDone) {
        Write-Host "`nHoàn tất tất cả kịch bản!" -ForegroundColor Green
        break
    }
    Start-Sleep -Seconds 2
}
