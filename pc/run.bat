@echo off
chcp 65001 >nul
cd /d "%~dp0"
where pythonw >nul 2>nul
if errorlevel 1 (
    where python >nul 2>nul || (echo 未找到 Python，请先安装 Python 3.10+ 并加入 PATH & pause & exit /b 1)
    python launcher.pyw
    if errorlevel 1 pause
) else (
    start "" pythonw launcher.pyw
)
