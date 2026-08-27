@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
git diff --name-only
echo === untracked modified ===
git status --short --untracked-files=all | findstr /C:"^.M" /C:" M" /C:"M "
