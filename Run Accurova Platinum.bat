@echo off
rem Starts Accurova Platinum in its own window. First run creates .venv, installs requirements
rem and adds Desktop and Start menu shortcuts; after that you can use those instead.
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Setting up Accurova Platinum for the first time...
  py -3 -m venv .venv || python -m venv .venv || goto :error
  .venv\Scripts\python -m pip install --upgrade pip >nul
)
rem Installs or updates dependencies only when requirements.txt changed (after a git pull).
.venv\Scripts\python -m accurova_platinum.deps || goto :error
if not exist "%USERPROFILE%\Desktop\Accurova Platinum.lnk" .venv\Scripts\python -m accurova_platinum.shortcut
rem pythonw: no console window. Problems are written to data\platinum.log.
start "" .venv\Scripts\pythonw.exe -m accurova_platinum
goto :eof
:error
echo.
echo Setup failed. Install Python 3.11 or newer from python.org and try again.
pause
