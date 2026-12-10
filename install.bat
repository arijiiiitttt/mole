@echo off
rem mole - one-click installer for Windows. Double-click this file.
setlocal
cd /d "%~dp0"
echo.
echo  mole installer
echo  --------------
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY goto nopython
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if errorlevel 1 goto nopython

set "MOLE_DIR=%LOCALAPPDATA%\mole"
echo  [1/3] Creating environment in %MOLE_DIR%\venv
%PY% -m venv "%MOLE_DIR%\venv"
if errorlevel 1 goto failed
echo  [2/3] Installing mole and windows-curses (for the terminal UI)
"%MOLE_DIR%\venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check --upgrade . windows-curses
if errorlevel 1 goto failed

echo  [3/3] Adding the "mole" command to your PATH
if not exist "%MOLE_DIR%\bin" mkdir "%MOLE_DIR%\bin"
> "%MOLE_DIR%\bin\mole.cmd" echo @"%MOLE_DIR%\venv\Scripts\mole.exe" %%*
powershell -NoProfile -Command "$b='%MOLE_DIR%\bin'; $p=[Environment]::GetEnvironmentVariable('Path','User'); if (-not $p) {$p=''}; if (($p -split ';') -notcontains $b) {[Environment]::SetEnvironmentVariable('Path', ($p.TrimEnd(';') + ';' + $b).TrimStart(';'), 'User')}"

echo.
echo  Done! Open a NEW terminal window and run:   mole tui
echo  (Windows Terminal or any modern terminal gives the best colours.)
echo.
pause
exit /b 0

:nopython
echo.
echo  Python 3.9 or newer was not found.
echo  Install it from https://www.python.org/downloads/  (tick "Add python.exe to PATH"), then double-click this file again.
echo.
pause
exit /b 1

:failed
echo.
echo  Installation failed - see the message above. You need an internet connection for the first install.
echo.
pause
exit /b 1
