@echo off
rem Kassensturz starten (Windows: Doppelklick)
chcp 65001 >nul
cd /d "%~dp0"
if "%KASSENSTURZ_DATA%"=="" set KASSENSTURZ_DATA=%USERPROFILE%\Kassensturz-Daten
if not exist "%KASSENSTURZ_DATA%" mkdir "%KASSENSTURZ_DATA%"
set PATH=%USERPROFILE%\.local\bin;%PATH%

where uv >nul 2>&1
if errorlevel 1 (
  echo == Einmalige Einrichtung: installiere uv ^(Python-Paketmanager von astral.sh^) ==
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex" || goto fail
  set PATH=%USERPROFILE%\.local\bin;%PATH%
)

set EXTRAS=
if exist "%KASSENSTURZ_DATA%\.dkb-web" set EXTRAS=--extra dkb-web
echo == Pruefe Programmpakete ==
uv sync --quiet --python 3.12 %EXTRAS% || goto fail

if exist "%KASSENSTURZ_DATA%\.netzwerk" goto run
set /p NET=Soll Kassensturz auch vom Handy im selben WLAN erreichbar sein? (j/n)
if /i "%NET%"=="j" (echo 0.0.0.0> "%KASSENSTURZ_DATA%\.netzwerk") else (echo 127.0.0.1> "%KASSENSTURZ_DATA%\.netzwerk")

:run
set /p HOST=<"%KASSENSTURZ_DATA%\.netzwerk"
echo == Kassensturz laeuft. Fenster offen lassen, Strg+C beendet. Deine Daten: %KASSENSTURZ_DATA% ==
uv run --python 3.12 kassensturz serve --host %HOST% --open
pause
exit /b 0

:fail
echo Etwas ist schiefgelaufen - siehe Meldung oben.
pause
exit /b 1
