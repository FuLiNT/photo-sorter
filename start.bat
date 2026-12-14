@echo off
setlocal
rem The virtual environment lives in a short path to avoid Windows long-path errors.
set "VENV=%LOCALAPPDATA%\PhotoSorter\venv"
rem Reinstall when the package list changes.
fc /b "%~dp0requirements.txt" "%VENV%\installed.txt" >nul 2>&1 && goto run
echo Setting up: downloading packages...
python -m venv "%VENV%" || goto fail
"%VENV%\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt" || goto fail
copy /y "%~dp0requirements.txt" "%VENV%\installed.txt" >nul
:run
start "" "%VENV%\Scripts\pythonw.exe" "%~dp0app.py"
exit /b 0
:fail
echo Setup failed.
pause
exit /b 1
