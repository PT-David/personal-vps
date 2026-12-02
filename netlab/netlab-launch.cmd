@echo off
setlocal
set "PYTHONUTF8=1"
chcp 65001 >nul
if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" (
    "%VIRTUAL_ENV%\Scripts\python.exe" "%~dp0netlab.py" %*
    goto done
)
if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" "%~dp0netlab.py" %*
    goto done
)
where py.exe >nul 2>&1
if not errorlevel 1 (
    py -3 "%~dp0netlab.py" %*
    goto done
)
where python.exe >nul 2>&1
if not errorlevel 1 (
    python.exe "%~dp0netlab.py" %*
    goto done
)
echo Python 3.10 or newer is required. See README.md.
pause
exit /b 1
:done
set "RESULT=%errorlevel%"
pause
exit /b %RESULT%
