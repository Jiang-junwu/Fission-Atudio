# Fission Studio 装机版同步脚本
# 用法：在 PowerShell (管理员) 跑：
#   & 'D:\projects\fission-studio\scripts\sync_install.ps1'

$ErrorActionPreference = 'Stop'
$install = 'C:\Users\EDY\AppData\Local\Programs\Fission Studio'
$src = 'D:\projects\fission-studio'

# 校验安装目录存在
if (-not (Test-Path $install)) {
    Write-Host "[ERROR] 装机版目录不存在: $install" -ForegroundColor Red
    exit 1
}

Write-Host '[1/5] 同步 server.py' -ForegroundColor Cyan
Copy-Item "$src\server.py" "$install\resources\server.py" -Force

Write-Host '[2/5] 同步 modules/*' -ForegroundColor Cyan
Copy-Item "$src\modules\*" "$install\resources\modules\" -Recurse -Force

Write-Host '[3/5] 同步 static/* (前端)' -ForegroundColor Cyan
Copy-Item "$src\static\index.html" "$install\resources\static\index.html" -Force
if (Test-Path "$src\static\canvas\canvas.bundle.js") {
    Copy-Item "$src\static\canvas\canvas.bundle.js" "$install\resources\static\canvas\canvas.bundle.js" -Force
}
if (Test-Path "$src\static\canvas\canvas.css") {
    Copy-Item "$src\static\canvas\canvas.css" "$install\resources\static\canvas\canvas.css" -Force
}

Write-Host '[4/5] 同步 PyInstaller 后端 (fission-backend)' -ForegroundColor Cyan
if (Test-Path "$src\dist\fission-backend") {
    if (Test-Path "$install\resources\fission-backend") {
        Remove-Item "$install\resources\fission-backend" -Recurse -Force
    }
    Copy-Item "$src\dist\fission-backend" "$install\resources\fission-backend" -Recurse -Force
} else {
    Write-Host '  [SKIP] dist/fission-backend 不存在（没重打 PyInstaller）' -ForegroundColor Yellow
}

Write-Host '[5/5] 清 __pycache__' -ForegroundColor Cyan
if (Test-Path "$install\resources\modules\__pycache__") {
    Get-ChildItem "$install\resources\modules\__pycache__" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
}
if (Test-Path "$install\resources\__pycache__") {
    Get-ChildItem "$install\resources\__pycache__" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
}

Write-Host ''
Write-Host '[DONE] 装机版同步完成' -ForegroundColor Green
Write-Host "  PyInstaller 后端: 改 server.py / modules 时必跑"
Write-Host "  前端:             改 static/* 时必跑"
Write-Host "  app.asar (Electron main.js): 改 electron/main.js 时必跑 NSIS 重装"
Write-Host ''
Write-Host '注意: app.asar 包含 main.js/preload.js/canvas bundle，需重打 NSIS 才能生效。'
Write-Host '      同步脚本不重打 app.asar，需手动重打 NSIS 或用户在线升级到下一版本。'