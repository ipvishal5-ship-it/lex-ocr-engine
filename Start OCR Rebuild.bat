@echo off
setlocal
set "ROOT=%~dp0"
set "PYTHON=%USERPROFILE%\Documents\Kairologic_lex\ocr\.venv\Scripts\python.exe"
set "PYTHONPATH=%ROOT%..\..\work\deps;%ROOT%prototype"
if not exist "%PYTHON%" (
  echo The Python environment was not found: %PYTHON%
  echo See prototype\README.md for setup instructions.
  pause
  exit /b 1
)
"%PYTHON%" "%ROOT%prototype\desktop_app.py"
if errorlevel 1 pause
