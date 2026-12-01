@echo off
rem Kassensturz starten (Windows: Doppelklick).
rem Nur zum Ausprobieren: Kassensturz ist dann nur auf diesem Rechner erreichbar (127.0.0.1),
rem nie im WLAN. Die echte Installation mit Bankdaten laeuft auf dem Mac (install-mac.command).
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "UV_VERSION=0.11.32"
set "UV_SHA256=acfde570451cfdb8689fa159a138ee805ba4e241c466432750302c86254b0984"
set "UV_DIR=%USERPROFILE%\.local\bin"
set "PATH=%UV_DIR%;%PATH%"

where uv >nul 2>&1
if errorlevel 1 call :install_uv
if errorlevel 1 goto fail

echo == Pruefe Programmpakete ==
uv sync --locked --quiet --python 3.12 || goto fail
echo == Kassensturz laeuft nur auf diesem Rechner: http://127.0.0.1:8484 - Fenster offen lassen, Strg+C beendet ==
uv run --locked --python 3.12 kassensturz serve --open
pause
exit /b 0

:install_uv
rem uv in einer festen Version laden und die Pruefsumme pruefen. Nichts wird ungeprueft ausgefuehrt.
echo == Einmalige Einrichtung: lade uv %UV_VERSION% (Python-Paketmanager von astral.sh) ==
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $f=Join-Path $env:TEMP 'kassensturz-uv.zip'; Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/astral-sh/uv/releases/download/%UV_VERSION%/uv-x86_64-pc-windows-msvc.zip' -OutFile $f; if ((Get-FileHash -Algorithm SHA256 $f).Hash.ToLower() -ne '%UV_SHA256%') { Remove-Item $f; Write-Host 'Die Pruefsumme von uv stimmt nicht - nichts installiert.'; exit 1 }; New-Item -ItemType Directory -Force '%UV_DIR%' | Out-Null; Expand-Archive -Force $f '%UV_DIR%'; Remove-Item $f"
exit /b %errorlevel%

:fail
echo Etwas ist schiefgelaufen - siehe Meldung oben.
pause
exit /b 1
