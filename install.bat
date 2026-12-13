@echo off
rem mole - one-click installer for Windows. Double-click this file.
setlocal EnableExtensions
cd /d "%~dp0"
echo.
echo  mole installer
echo  --------------

set "PY="
where py >nul 2>nul
if not errorlevel 1 (
  py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
  if not errorlevel 1 set "PY=py -3"
)
if not defined PY (
  where python >nul 2>nul
  if not errorlevel 1 (
    python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
    if not errorlevel 1 set "PY=python"
  )
)
if not defined PY goto nopython

set "MOLE_DIR=%LOCALAPPDATA%\mole"
echo  [1/4] Creating environment in %MOLE_DIR%\venv
%PY% -m venv --clear "%MOLE_DIR%\venv"
if errorlevel 1 goto failed

echo  [2/4] Installing mole and windows-curses (for the terminal UI)
"%MOLE_DIR%\venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check --upgrade . windows-curses
if errorlevel 1 goto failed

echo  [3/4] Creating the "mole" command
if not exist "%MOLE_DIR%\bin" mkdir "%MOLE_DIR%\bin"
> "%MOLE_DIR%\bin\mole.cmd" echo @"%%~dp0..\venv\Scripts\mole.exe" %%*

echo  [4/4] Adding it to your PATH
powershell -NoProfile -ExecutionPolicy Bypass -Command "$k=[Microsoft.Win32.Registry]::CurrentUser.CreateSubKey('Environment'); $p=[string]$k.GetValue('Path','','DoNotExpandEnvironmentNames'); $b='%MOLE_DIR%\bin'; if (($p -split ';') -notcontains $b) { $k.SetValue('Path', (($p.TrimEnd(';') + ';' + $b).TrimStart(';')), [Microsoft.Win32.RegistryValueKind]::ExpandString) }; $k.Close()"
rem setx also broadcasts the environment change so newly opened terminals see the new PATH
setx MOLE_HOME "%MOLE_DIR%" >nul 2>nul

"%MOLE_DIR%\bin\mole.cmd" --version
if errorlevel 1 goto failed
echo.
echo  Done! Close this window, open a NEW terminal (Windows Terminal / PowerShell / cmd) and run:
echo        mole tui
echo  If "mole" is still not found, run it by full path once:  "%MOLE_DIR%\bin\mole.cmd" doctor
echo.
pause
exit /b 0

:nopython
echo.
echo  Python 3.9 or newer was not found.
echo  Install it from https://www.python.org/downloads/  and tick "Add python.exe to PATH",
echo  then double-click this file again. (The Microsoft Store "python" stub does not count.)
echo.
pause
exit /b 1

:failed
echo.
echo  Installation failed - read the message above. The first install needs an internet connection.
echo.
pause
exit /b 1
