@echo off
rem Started by the settings page: stdout goes to the page's pipe, which also writes .strata-mcp\server.log.
cd /d "%~dp0"
call "%~dp0START-HERE.bat" --yes
