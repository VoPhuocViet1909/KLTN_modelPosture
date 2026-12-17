@echo off
setlocal
cd /d "%~dp0"
REM Use the project venv. Build dependency: pyinstaller==6.22.3
REM Options (name, icon, data files) live in kltn-desktop.spec.
python -m PyInstaller --noconfirm kltn-desktop.spec
if errorlevel 1 exit /b 1
echo 1>dist\kltn-desktop\release-layout-v1
echo Open dist\kltn-desktop\kltn-desktop.exe (keep the whole folder).
REM Never copy app_config.json, outbox, credentials or runtime logs into a release.
