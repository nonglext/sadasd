@echo off
cd /d "%~dp0"

set EXE=UsernameChecker.exe

echo Removing previous EXE and build folders...
if exist "%EXE%" del /f /q "%EXE%"
if exist DiscordUsernameChecker.exe del /f /q DiscordUsernameChecker.exe 2>nul
if exist dist rmdir /s /q dist 2>nul
if exist build rmdir /s /q build 2>nul
if exist _pyi_build rmdir /s /q _pyi_build 2>nul
for %%F in (DiscordUsernameChecker.spec UsernameChecker.spec) do if exist "%%F" del /f /q "%%F"

echo Installing dependencies...
py -m pip install -r requirements.txt -q

REM Hardening (best-effort): optimized bytecode, strip symbols. PyInstaller apps can
REM still be unpacked; for stronger protection use a commercial obfuscator (e.g. PyArmor).
set PYTHONOPTIMIZE=2
set PYTHONDONTWRITEBYTECODE=1

echo Building %EXE% (optimized bytecode + strip + console for print output)...
py -m PyInstaller ^
  --onefile ^
  --noconsole ^
  --name UsernameChecker ^
  --distpath . ^
  --workpath _pyi_build ^
  --specpath _pyi_build ^
  --clean ^
  --noconfirm ^
  --optimize 2 ^
  -s ^
  --python-option O ^
  discord_checker_app.py

echo Cleaning work folder...
if exist _pyi_build rmdir /s /q _pyi_build 2>nul

if exist "%EXE%" (
  echo.
  echo OK: %CD%\%EXE%
) else (
  echo.
  echo Build failed. If -s strip errors on your PC, remove -s from this script and retry.
)
pause
