@echo off
setlocal
cd /d "%~dp0"
set PYTHONUTF8=1
set "PY=.venv\Scripts\python.exe"
if exist "%PY%" goto install
where py >nul 2>nul
if errorlevel 1 goto python
py -3.12 -m venv .venv
if exist "%PY%" goto install
:python
python -c "import sys; assert sys.version_info[:2]==(3,12)" >nul 2>nul
if errorlevel 1 goto needpython
python -m venv .venv
if errorlevel 1 goto fail
:install
"%PY%" -c "import sys,struct; assert sys.version_info[:2]==(3,12) and struct.calcsize('P')==8"
if errorlevel 1 goto needpython
echo Installing the pinned Windows CUDA environment...
"%PY%" -m pip install --index-url https://download.pytorch.org/whl/cu128 --no-deps torch==2.8.0+cu128 torchaudio==2.8.0+cu128
if errorlevel 1 goto fail
"%PY%" -m pip install -r requirements-lock.txt
if errorlevel 1 goto fail
"%PY%" -m pip check
if errorlevel 1 goto fail
"%PY%" pdf_font.py
if errorlevel 1 goto fail
"%PY%" -c "from local_runtime import configure; configure(); import shutil,sys; sys.exit(0 if shutil.which('ffmpeg') and shutil.which('ffprobe') else 1)"
if errorlevel 1 (
  echo Add FFmpeg with ffprobe to PATH and reopen the launcher.
  goto fail
)
echo Setup finished. Run Download-Models.cmd --only core or select Models in the app.
echo For speaker labels, accept Community-1 access and run HuggingFace-Login.cmd first.
if not defined QWEN_NO_PAUSE pause
exit /b 0
:needpython
echo Install 64-bit Python 3.12. An existing .venv must use the same Python version.
:fail
echo Setup could not finish. Check the message above.
if not defined QWEN_NO_PAUSE pause
exit /b 1
