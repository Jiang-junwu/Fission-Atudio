@echo off
setlocal
chcp 65001 >nul

set "PROJECT_DIR=%~dp0"
set "PYTHON_EXE=C:\Program Files\WindowsApps\PythonSoftwareFoundation.Python.3.12_3.12.2800.0_x64__qbz5n2kfra8p0\python3.12.exe"
set "EXTRA_SITE=C:\Users\EDY\AppData\Local\Packages\PythonSoftwareFoundation.Python.3.12_qbz5n2kfra8p0\LocalCache\local-packages\Python312\site-packages"

set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONPATH=%EXTRA_SITE%;%PROJECT_DIR%;%PYTHONPATH%"

set "GEMINI_API_URL=https://api.openlux.ai/v1"
set "GEMINI_MODEL=gemini-3.1-flash-lite-image"

cd /d "%PROJECT_DIR%"

echo Starting server at http://127.0.0.1:5500
"%PYTHON_EXE%" server.py
