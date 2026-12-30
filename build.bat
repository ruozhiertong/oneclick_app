@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

echo ================================================
echo 开始执行 python build.py
echo ================================================
echo.

python build.py
set "EXIT_CODE=%ERRORLEVEL%"

echo.
if "%EXIT_CODE%"=="0" (
    echo 构建脚本执行完成。
) else (
    echo 构建脚本执行失败，退出码：%EXIT_CODE%
)

echo.
pause
endlocal & exit /b %EXIT_CODE%
