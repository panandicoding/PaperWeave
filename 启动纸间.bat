@echo off
chcp 65001 >nul
title 纸间 PaperWeave · 双语论文精修工作台
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" app.py --port 5180
  if errorlevel 1 pause
  exit /b
)

where py >nul 2>nul
if %errorlevel%==0 (
  py -3 app.py --port 5180
) else (
  where python >nul 2>nul
  if errorlevel 1 (
    echo.
    echo 未找到 Python。请先安装 Python 3.10 或更高版本，并勾选 "Add python.exe to PATH"。
    echo 下载地址: https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
  )
  python app.py --port 5180
)

if errorlevel 1 (
  echo.
  echo 启动失败。若缺少依赖，请先在当前目录执行:
  echo     python -m pip install -r requirements.txt
  echo.
  pause
)
