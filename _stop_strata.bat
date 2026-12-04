@echo off
rem Stop the headless Strata server: find whoever listens on 8080 and end it.
setlocal enabledelayedexpansion
for /f "tokens=5" %%P in ('netstat -ano ^| findstr :8080 ^| findstr LISTENING') do (
  echo stopping pid %%P
  taskkill /PID %%P /F >nul 2>&1
)
echo done
