@echo off
rem Publish a new version: set it in src\version.py (or pass it), then this commits and pushes.
rem GitHub then builds + tests the Windows installer and Mac app (~10 min)
rem and installed copies offer the update on their next start.
rem Usage: release.bat 1.1.0   (or just double-click and type the number)
setlocal
cd /d "%~dp0"
where git >nul 2>nul || (echo Git is not installed: https://git-scm.com/download/win & pause & exit /b 1)
set VER=%~1
if "%VER%"=="" (
  for /f "tokens=2 delims==" %%v in ('findstr /b "__version__" src\version.py') do set VER=%%~v
)
set VER=%VER: =%
set VER=%VER:"=%
echo Releasing version %VER%
git config --global --add safe.directory "%CD:\=/%" >nul 2>nul
python scripts\set_version.py %VER% >nul 2>nul || py scripts\set_version.py %VER% >nul 2>nul
git pull --rebase --autostash origin main || goto :err
git add -A || goto :err
git commit -m "Reel Recorder %VER%" || echo (nothing new to commit)
git push origin main || goto :err
echo.
echo Done. Watch the build here (about 10 minutes):
echo   https://github.com/danh1999/FreeWindowsDesktopScreenRecorder/actions
pause
goto :eof
:err
echo FAILED - see the message above.
pause
exit /b 1
