@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
set "run=py -3"
py -3 -E -s -B -c "import sys,tkinter;sys.exit(sys.version_info < (3,10))" >nul 2>&1
if errorlevel 1 set "run=python"
%run% -E -s -B -c "import sys,tkinter;sys.exit(sys.version_info < (3,10))" >nul 2>&1
if errorlevel 1 goto missing
set "test="
if /i "%~1"=="--smoke" set "test=--smoke"
%run% -E -s -B -X utf8 gui.py %test%
if errorlevel 1 goto failed
popd
exit /b 0
:missing
echo Python 3.10+ with Tcl/Tk is required. See README.md.
goto stop
:failed
echo Unable to start the interface. See README.md.
:stop
if /i not "%~1"=="--smoke" pause
popd
exit /b 1
