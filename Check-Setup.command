#!/bin/bash
set -eu
cd -- "$(dirname -- "$0")"
export PATH="/opt/homebrew/bin:/opt/homebrew/opt/python@3.12/bin:/usr/local/bin:$PATH"
export PYTHONUTF8=1 GRADIO_ANALYTICS_ENABLED=False
if [ ! -x .venv/bin/python ]; then
    echo "Run Setup.command with native arm64 Python 3.12 first." >&2
    exit 1
fi
exec .venv/bin/python -u check_setup.py --load-models "$@"
