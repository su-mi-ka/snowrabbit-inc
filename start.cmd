@echo off
setlocal
cd /d "%~dp0"
if "%DASHBOARD_AUTH%"=="" if "%DASHBOARD_PASSWORD%"=="" (
  echo Set DASHBOARD_PASSWORD in the environment, then run this again.
  echo For loopback-only testing you may set DASHBOARD_AUTH=off
  exit /b 2
)
python -m paseo_mobile
