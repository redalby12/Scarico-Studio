@echo off
cd /d "%~dp0"
set PY=python
where py >nul 2>nul && set PY=py
%PY% --version >nul 2>nul || (echo Python non trovato. Installalo da python.org e spunta "Add to PATH". & pause & exit /b 1)
%PY% -c "import numpy, reportlab, ezdxf" >nul 2>nul || %PY% -m pip install -r requirements.txt
%PY% diagramma_fasature.py
if errorlevel 1 pause
