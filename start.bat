@echo off
rem Zum Entwickeln. Zum Benutzen gibt es ein Installationsprogramm, siehe docs/installation.md
rem Startet die Anwendung und oeffnet den Browser. Mit --demo: erfundene Daten.
cd /d "%~dp0"
where uv >nul 2>nul
if errorlevel 1 (
  echo Einfacher geht es mit dem Installationsprogramm, siehe docs\installation.md
  echo Hierfuer fehlt das Programm "uv": https://docs.astral.sh/uv/getting-started/installation/
  pause
  exit /b 1
)
uv run --no-dev finanzen %*
pause
