#!/bin/bash
set -eu
cd -- "$(dirname -- "$0")"
export PATH="/opt/homebrew/bin:/opt/homebrew/opt/python@3.12/bin:/usr/local/bin:$PATH"
export PYTHONUTF8=1
if [ "$(uname -m)" != arm64 ] || [ "$(uname -s)" != Darwin ] || [ "$(sw_vers -productVersion | cut -d. -f1)" -lt 15 ]; then
    echo "Use a native Apple Silicon terminal on macOS 15 or later." >&2
    exit 1
fi
if [ "$(sysctl -n hw.memsize)" -lt 17179869184 ]; then
    echo "The preview requires 16 GB or more of unified memory." >&2
    exit 1
fi
for tool in python3.12 ffmpeg ffprobe; do
    if ! command -v "$tool" >/dev/null; then
        echo "Install Python 3.12 and FFmpeg first. With Homebrew, run brew install python@3.12 ffmpeg" >&2
        exit 1
    fi
done
if [ ! -x .venv/bin/python ]; then
    python3.12 -m venv .venv
fi
.venv/bin/python -c 'import platform,sys; assert platform.machine()=="arm64" and sys.version_info[:2]==(3,12), "Use native arm64 Python 3.12"'
.venv/bin/python -m pip install --only-binary=:all: -r requirements-mac-lock.txt
.venv/bin/python -m pip check
.venv/bin/python pdf_font.py
chmod +x ./*.command
echo "Setup finished. Run ./Download-Models.command --only core or choose Models in the app."
echo "For speaker labels, accept Community-1 access and run HuggingFace-Login.command first."
