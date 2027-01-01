@echo off
setlocal
cd /d "%~dp0"
python -I -B -X utf8 desk28.py
if errorlevel 1 pause
endlocal
