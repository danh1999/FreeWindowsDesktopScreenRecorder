@echo off
rem Run from source (no install). First run installs the dependencies.
cd /d "%~dp0"
if not exist .venv (py -3.11 -m venv .venv || python -m venv .venv)
call .venv\Scripts\activate.bat
pip install -q -r requirements.txt
start "" pythonw src\app.py
