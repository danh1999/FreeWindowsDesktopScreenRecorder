@echo off
rem One-time: puts this folder on GitHub and publishes release v1.0.0.
rem Afterwards, release updates with:  git tag v1.0.1  then  git push origin v1.0.1
setlocal
cd /d "%~dp0"
if not exist .github\workflows\release.yml (
  echo Missing .github\workflows\release.yml - extract the full FreeWindowsDesktopScreenRecorder.zip here first.
  pause & exit /b 1
)
where git >nul 2>nul || (echo Git is not installed: https://git-scm.com/download/win & pause & exit /b 1)
git config --global --add safe.directory "%CD:\=/%" >nul 2>nul
if not exist .git (
  git init -b main || goto :err
  git remote add origin https://github.com/danh1999/FreeWindowsDesktopScreenRecorder.git || goto :err
)
git add -A || goto :err
git commit -m "Reel Recorder 1.0.0: settings panel, window capture, Reel camera, installer and auto-update" || echo (nothing new to commit)
git push -u origin main || goto :err
git tag v1.0.0 2>nul
git push origin v1.0.0 || goto :err
echo.
echo Pushed. GitHub is now building the installer (about 5 minutes):
echo   https://github.com/danh1999/FreeWindowsDesktopScreenRecorder/actions
echo When it finishes, download it from:
echo   https://github.com/danh1999/FreeWindowsDesktopScreenRecorder/releases
pause
goto :eof
:err
echo FAILED - see the message above.
pause
exit /b 1
