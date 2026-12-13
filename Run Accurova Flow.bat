@echo off
rem Starts Accurova Flow and opens it in the browser. First run creates .venv and installs requirements.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Setting up Accurova Flow for the first time...
  py -3 -m venv .venv || python -m venv .venv || goto :error
  .venv\Scripts\python -m pip install --upgrade pip >nul
  .venv\Scripts\python -m pip install -r requirements.txt || goto :error
)
.venv\Scripts\python -m accurova_flow
goto :eof
:error
echo.
echo Setup failed. Install Python 3.11 or newer from python.org and try again.
pause
