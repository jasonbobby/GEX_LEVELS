#!/usr/bin/env bash
# macOS / Linux launcher. Same as start.bat:  ./start.sh  |  ./start.sh --demo  |  ./start.sh --phone
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  echo "First run: setting up Python packages..."
  python3 -m venv .venv
  .venv/bin/python -m pip install --upgrade pip
fi
.venv/bin/python -m pip install -q -r requirements.txt
exec .venv/bin/python server.py "$@"
