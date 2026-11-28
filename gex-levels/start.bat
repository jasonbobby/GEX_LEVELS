@echo off
cd /d "%~dp0"
if not exist .venv (
  echo First run: setting up Python packages...
  py -3 -m venv .venv 2>nul || python -m venv .venv
  call .venv\Scripts\activate.bat
  python -m pip install --upgrade pip
) else (
  call .venv\Scripts\activate.bat
)
pip install -q -r requirements.txt
python server.py %*
pause
