@echo off
setlocal
cd /d "%~dp0"
python todo_server.py %*
