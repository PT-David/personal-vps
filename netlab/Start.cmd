@echo off
setlocal
set "PYTHONDONTWRITEBYTECODE=1"
set "NETLAB_ROOT=%~dp0."
if exist "%~dp0app\netlab-launch.cmd" (
    call "%~dp0app\netlab-launch.cmd" start %*
) else (
    call "%~dp0netlab-launch.cmd" start %*
)
exit /b %errorlevel%
