@echo off
setlocal
chcp 65001 >nul

set "PROJECT_DIR=%~dp0"
set "PYTHON_EXE=C:\Program Files\WindowsApps\PythonSoftwareFoundation.Python.3.12_3.12.2800.0_x64__qbz5n2kfra8p0\python3.12.exe"
set "FALLBACK_PYTHON=C:\Users\EDY\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
set "EXTRA_SITE=C:\Users\EDY\AppData\Local\Packages\PythonSoftwareFoundation.Python.3.12_qbz5n2kfra8p0\LocalCache\local-packages\Python312\site-packages"

if not exist "%PYTHON_EXE%" (
  set "PYTHON_EXE=%FALLBACK_PYTHON%"
)

if not exist "%PYTHON_EXE%" (
    echo [错误] 找不到可用的 Python 3.12
    pause
    exit /b 1
)

if not exist "%EXTRA_SITE%\fastapi" (
  echo [错误] 项目依赖不完整，请先安装 requirements.txt
  pause
  exit /b 1
)

set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONPATH=%EXTRA_SITE%;%PROJECT_DIR%;%PYTHONPATH%"

set "GEMINI_API_URL=https://api.openlux.ai/v1"
if not defined GEMINI_API_KEY if not defined OPENLUX_API_KEY (
  echo [错误] 未在本机环境变量中找到 GEMINI_API_KEY 或 OPENLUX_API_KEY
  echo 请设置用户环境变量后重新打开此启动窗口。
  pause
  exit /b 1
)
set "GEMINI_MODEL=gemini-2.5-flash"

cd /d "%PROJECT_DIR%"

echo 正在启动 fission studio...
echo 地址：http://127.0.0.1:5500
"%PYTHON_EXE%" server.py

echo.
echo 服务已停止。
pause
