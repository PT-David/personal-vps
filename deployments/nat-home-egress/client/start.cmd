@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONDONTWRITEBYTECODE=1
set "runner=py -3"
py -3 -c "import sys;assert sys.version_info >= (3,10)" >nul 2>&1
if errorlevel 1 set "runner=python"
%runner% -c "import sys;assert sys.version_info >= (3,10)" >nul 2>&1
if errorlevel 1 (
 echo Python 3.10+ is required.
 pause
 exit /b 1
)
:menu
echo.
echo 1  首次设置，选择 GUI 规则集和四个原固定节点
echo 2  预览两个固定协议组合
echo 3  首次同步三组合，先复制两行跳跃链接
echo 4  日常同步，复用本机保存的跳跃端口
echo 5  打开当前发布目录
echo 6  检查 v2rayN 当前加载的配置
echo 7  回滚发布版本
echo 8  Windows 引导验证
echo 9  仅发布两个固定协议组合
echo 0  退出
choice /c 1234567890 /n
set "n=%errorlevel%"
if "%n%"=="10" exit /b 0
if "%n%"=="1" %runner% -B sync.py setup
if "%n%"=="2" %runner% -B sync.py preview --fixed
if "%n%"=="3" %runner% -B sync.py sync --links
if "%n%"=="4" %runner% -B sync.py sync
if "%n%"=="5" %runner% -B sync.py where
if "%n%"=="6" %runner% -B sync.py check
if "%n%"=="7" %runner% -B sync.py rollback
if "%n%"=="8" %runner% -B verify_windows.py
if "%n%"=="9" %runner% -B sync.py sync --fixed
pause
goto menu
