@echo off
setlocal
set "PYTHONUTF8=1"
set "NETLAB_ROOT=%~f1"
chcp 65001 >nul
if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" (
    "%VIRTUAL_ENV%\Scripts\python.exe" "%~dp0netlab.py" --data-dir "%NETLAB_ROOT%" %~2
    goto done
)
if exist "%NETLAB_ROOT%\.venv\Scripts\python.exe" (
    "%NETLAB_ROOT%\.venv\Scripts\python.exe" "%~dp0netlab.py" --data-dir "%NETLAB_ROOT%" %~2
    goto done
)
where py.exe >nul 2>&1
if not errorlevel 1 (
    py -3 "%~dp0netlab.py" --data-dir "%NETLAB_ROOT%" %~2
    goto done
)
where python.exe >nul 2>&1
if not errorlevel 1 (
    python.exe "%~dp0netlab.py" --data-dir "%NETLAB_ROOT%" %~2
    goto done
)
echo Python 3.10 or newer is required. See README.txt or README.md.
pause
exit /b 1
:done
set "RESULT=%errorlevel%"
pause
exit /b %RESULT%
