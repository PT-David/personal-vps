@echo off
setlocal
set "PYTHONDONTWRITEBYTECODE=1"
set "NETLAB_ROOT=%~dp0."
if exist "%~dp0app\netlab-launch.cmd" (
    call "%~dp0app\netlab-launch.cmd" self-check %*
) else (
    call "%~dp0netlab-launch.cmd" self-check %*
)
exit /b %errorlevel%
