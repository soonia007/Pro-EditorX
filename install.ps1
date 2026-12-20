# Pro-EditorX installer for Windows. Run in this folder:
#   powershell -ExecutionPolicy Bypass -File install.ps1
# Sets up Python 3.11+ in .venv, installs Pro-EditorX (+ CUDA libs when an NVIDIA GPU is found),
# creates config.yaml, checks ffmpeg, runs `proeditorx doctor`. Safe to run again (updates).
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Set-Location -Path $PSScriptRoot
Write-Host "== Pro-EditorX: ติดตั้ง / อัปเดต ==" -ForegroundColor Cyan

function Find-Python {
    foreach ($v in @("3.12", "3.13", "3.11")) {
        try {
            $exe = & py "-$v" -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $exe) { return $exe.Trim() }
        } catch { }
    }
    try {
        $ok = & python -c "import sys; print(sys.version_info >= (3, 11))" 2>$null
        if ($ok -eq "True") { return (& python -c "import sys; print(sys.executable)").Trim() }
    } catch { }
    return $null
}

# 1. Python 3.11+
$py = Find-Python
if (-not $py) {
    Write-Host "ไม่พบ Python 3.11 ขึ้นไป" -ForegroundColor Red
    Write-Host "ติดตั้งด้วยคำสั่ง:  winget install -e --id Python.Python.3.12   แล้วเปิดหน้าต่างใหม่และรันสคริปต์นี้อีกครั้ง"
    exit 1
}
Write-Host "Python: $py"

# 2. .venv + packages
$venvPy = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Write-Host "สร้าง .venv ..."
    & $py -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "สร้าง .venv ไม่สำเร็จ" }
}
& $venvPy -m pip install --upgrade pip
$gpu = $null
try { $gpu = & nvidia-smi --query-gpu=name --format=csv,noheader 2>$null } catch { }
if ($gpu) { $extra = "dev,cuda"; Write-Host "พบการ์ดจอ NVIDIA: $gpu (ติดตั้ง CUDA libs ด้วย)" } else { $extra = "dev" }
& $venvPy -m pip install -e ".[$extra]"
if ($LASTEXITCODE -ne 0) { throw "pip install ไม่สำเร็จ (ดูข้อความด้านบน)" }

# 3. config.yaml
if (-not (Test-Path "config.yaml")) {
    Copy-Item "config.example.yaml" "config.yaml"
    Write-Host "สร้าง config.yaml แล้ว"
}

# 4. ffmpeg
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    $answer = Read-Host "ไม่พบ ffmpeg: ติดตั้งด้วย winget เลยไหม? (y/N)"
    if ($answer -eq "y") {
        winget install -e --id Gyan.FFmpeg --accept-source-agreements --accept-package-agreements
        Write-Host "ติดตั้ง ffmpeg แล้ว: ปิดหน้าต่างนี้ เปิดใหม่ แล้วรันสคริปต์อีกครั้งเพื่อตรวจ" -ForegroundColor Yellow
    } else {
        Write-Host "ต้องมี ffmpeg ก่อนใช้งาน:  winget install -e --id Gyan.FFmpeg"
    }
}

# 5. doctor
Write-Host ""
& (Join-Path $PSScriptRoot ".venv\Scripts\proeditorx.exe") doctor
Write-Host ""
Write-Host "เสร็จแล้ว: ดับเบิลคลิก ProEditorX.bat เพื่อเปิดโปรแกรม" -ForegroundColor Green
