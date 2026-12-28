@echo off
cd /d "%~dp0"
set "PY="
for %%C in (py python) do if not defined PY ( %%C -c "import tkinter" >nul 2>nul && set "PY=%%C" )
for /d %%D in ("%LOCALAPPDATA%\Python\pythoncore-*" "%LOCALAPPDATA%\Programs\Python\Python3*" "%ProgramFiles%\Python3*") do if not defined PY if exist "%%~D\python.exe" set "PY=%%~D\python.exe"
if not defined PY ( pymanager exec "Avvia Scarico Studio.py" && exit /b )
if not defined PY goto none
"%PY%" "Avvia Scarico Studio.py"
if errorlevel 1 pause
exit /b
:none
echo Non trovo Python. Disinstalla "Python Launcher" e le vecchie versioni di Python,
echo poi apri il Prompt dei comandi e scrivi:  pymanager install 3.15
pause
