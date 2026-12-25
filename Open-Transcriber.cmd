@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set GRADIO_ANALYTICS_ENABLED=False
if not exist ".venv\Scripts\python.exe" (
  echo Run Setup.cmd first.
  if not defined QWEN_NO_PAUSE pause
  exit /b 1
)
".venv\Scripts\python.exe" -u ui.py %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" if not defined QWEN_NO_PAUSE pause
exit /b %CODE%
