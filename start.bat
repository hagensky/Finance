@echo off
rem Startet die Anwendung und oeffnet den Browser. Mit --demo: erfundene Daten.
cd /d "%~dp0"
where uv >nul 2>nul
if errorlevel 1 (
  echo Das Programm "uv" fehlt. Installation: https://docs.astral.sh/uv/getting-started/installation/
  pause
  exit /b 1
)
uv run --no-dev finanzen %*
pause
