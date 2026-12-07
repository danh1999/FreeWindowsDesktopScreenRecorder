@echo off
rem Local build: creates dist\installer\ReelRecorder-Setup-<version>.exe
rem Needs Python 3.11 and Inno Setup 6 (https://jrsoftware.org/isdl.php).
setlocal
cd /d "%~dp0"
if not exist .venv (py -3.11 -m venv .venv || python -m venv .venv)
call .venv\Scripts\activate.bat
python -m pip install -q --upgrade pip
pip install -q -r requirements.txt pyinstaller==6.11.1 || goto :err
for /f "tokens=2 delims==" %%v in ('findstr /b "__version__" src\version.py') do set VER=%%~v
set VER=%VER: =%
set VER=%VER:"=%
python scripts\set_version.py %VER% || goto :err
pyinstaller --noconfirm ReelRecorder.spec || goto :err
set ISCC="%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist %ISCC% set ISCC="%LocalAppData%\Programs\Inno Setup 6\ISCC.exe"
if not exist %ISCC% (
  echo.
  echo App built in dist\ReelRecorder\ - install Inno Setup 6 to also build the installer.
  goto :eof
)
%ISCC% /DAppVersion=%VER% installer\ReelRecorder.iss || goto :err
echo.
echo Done: dist\installer\ReelRecorder-Setup-%VER%.exe
goto :eof
:err
echo BUILD FAILED
exit /b 1
