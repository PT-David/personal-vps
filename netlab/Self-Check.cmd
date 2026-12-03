@echo off
setlocal
set "PYTHONDONTWRITEBYTECODE=1"
if exist "%~dp0app\netlab-launch.cmd" (
    call "%~dp0app\netlab-launch.cmd" "%~dp0." self-check
) else (
    call "%~dp0netlab-launch.cmd" "%~dp0." self-check
)
exit /b %errorlevel%
