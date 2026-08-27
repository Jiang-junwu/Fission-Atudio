@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHON_EXE=C:\Program Files\WindowsApps\PythonSoftwareFoundation.Python.3.12_3.12.2800.0_x64__qbz5n2kfra8p0\python3.12.exe"
set "EXTRA_SITE=C:\Users\EDY\AppData\Local\Packages\PythonSoftwareFoundation.Python.3.12_qbz5n2kfra8p0\LocalCache\local-packages\Python312\site-packages"
set "PYTHONPATH=%EXTRA_SITE%;%~dp0;%PYTHONPATH%"
del /q temp\canvas_shot_jobs\*.json 2>nul
"%PYTHON_EXE%" test_frontend_smoke.py 2>&1 | findstr /C:"通过" /C:"FAIL"
