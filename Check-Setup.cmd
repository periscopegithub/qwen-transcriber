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
".venv\Scripts\python.exe" -u check_setup.py --load-models %*
set "CODE=%ERRORLEVEL%"
if not defined QWEN_NO_PAUSE pause
exit /b %CODE%
