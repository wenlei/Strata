@echo off
rem Start Strata without prompting: START-HERE.bat carries the env (app updater) and runs setup.py.
cd /d "%~dp0"
call "%~dp0START-HERE.bat" --yes > ".strata-mcp\server.log" 2>&1
