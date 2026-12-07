@echo off
rem One-click start for Windows: starts clipmind in Docker and opens it in its own window.
rem The first run also adds a clipmind icon to the Desktop and the Start menu.
rem Closing the clipmind window stops it (set CLIPMIND_KEEP_RUNNING=1 to keep it running). Stop by hand: stop.bat
rem Port: 8765, or the next free one if another app has it (remembered in data\.port). CLIPMIND_HOST_PORT=N
rem forces a port.
setlocal
title clipmind
cd /d "%~dp0"

rem an update the app asked for (data\.update-to) is applied first. update.ps1 replaces this file, so this
rem exits on the same line that hands over (cmd reads a batch file as it goes)
if exist "%~dp0data\.update-to" goto applyUpdate

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launcher\port.ps1" -Root "%~dp0." -Forced "%CLIPMIND_HOST_PORT%"
set "PORTCODE=%errorlevel%"
if "%PORTCODE%"=="2" (
  echo Port %CLIPMIND_HOST_PORT% is used by another app. Close it, or choose another port: set CLIPMIND_HOST_PORT=8780
  pause
  exit /b 1
)
if "%PORTCODE%"=="1" (
  echo No free port between 8765 and 8799. Close another app, then start clipmind again.
  pause
  exit /b 1
)
set /p CLIPMIND_HOST_PORT=<"%~dp0data\.port"
if "%PORTCODE%"=="3" echo Another app uses clipmind's usual port, so clipmind uses port %CLIPMIND_HOST_PORT%.
set "URL=http://127.0.0.1:%CLIPMIND_HOST_PORT%"

where docker >nul 2>nul
if not errorlevel 1 goto haveDocker
echo Docker is not installed. The download page is opening: install Docker Desktop, then start clipmind again.
start "" https://www.docker.com/products/docker-desktop/
pause
exit /b 1
:haveDocker

docker info >nul 2>nul
if not errorlevel 1 goto dockerOk
echo Starting Docker Desktop...
set "DD=%ProgramFiles%\Docker\Docker\Docker Desktop.exe"
if exist "%DD%" start "" "%DD%"
set /a tries=0
:waitDocker
timeout /t 2 /nobreak >nul
docker info >nul 2>nul
if not errorlevel 1 goto dockerOk
set /a tries+=1
if %tries% lss 90 goto waitDocker
echo Docker did not start in 3 minutes. Open Docker Desktop, wait until it says it is running, then start clipmind again.
pause
exit /b 1
:dockerOk

echo Starting clipmind (the first time downloads the app, about 1 GB, which takes a few minutes)...
docker compose up -d --build
if not errorlevel 1 goto started
echo Starting failed. See the messages above.
pause
exit /b 1
:started

set /a tries=0
:waitApp
rem it is clipmind answering (not just anything on this port)
curl -sf "%URL%/api/settings" 2>nul | findstr /c:"threshold" >nul
if not errorlevel 1 goto appOk
set /a tries+=1
if %tries% geq 60 goto appSlow
timeout /t 2 /nobreak >nul
goto waitApp
:appSlow
echo The app did not answer at %URL%. Logs: docker compose logs -f
pause
exit /b 1
:appOk

rem Desktop + Start menu icon (kept up to date on every start)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launcher\make-shortcut.ps1" -Root "%~dp0." >nul 2>nul

echo clipmind is running at %URL%
echo First time? Go to Settings, then Speech and AI, and paste your Mistral and AssemblyAI keys.

rem open in its own window: Edge app mode (part of Windows 10/11) with its own profile, so the window is
rem its own process and closing it can stop clipmind. Without Edge: the default browser, and stop.bat stops it.
set "PROFILE=%~dp0data\.window"
set "EDGE=%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"
if not exist "%EDGE%" set "EDGE=%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"
if not exist "%EDGE%" goto plainBrowser
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launcher\window.ps1" -Action isopen -Root "%~dp0." >nul 2>nul
if not errorlevel 1 goto alreadyOpen
if not "%CLIPMIND_KEEP_RUNNING%"=="" goto alreadyOpen
echo Closing the clipmind window stops clipmind. You can minimise this window.
start "" "%EDGE%" --app="%URL%" --user-data-dir="%PROFILE%" --no-first-run --no-default-browser-check
timeout /t 5 /nobreak >nul
rem watch the window: closed = stop clipmind; an update asked for in the app = close it and update
:watch
if exist "%~dp0data\.update-to" goto updateNow
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launcher\window.ps1" -Action isopen -Root "%~dp0." >nul 2>nul
if errorlevel 1 goto windowClosed
timeout /t 3 /nobreak >nul
goto watch
:windowClosed
echo The clipmind window was closed: stopping clipmind...
call "%~dp0stop.bat" nopause
exit /b 0
:updateNow
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launcher\window.ps1" -Action close -Root "%~dp0." >nul 2>nul
:applyUpdate
echo Updating clipmind. It opens again by itself when it is done.
start "clipmind update" /min powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0launcher\update.ps1" -Root "%~dp0." & exit /b 0
:alreadyOpen
start "" "%EDGE%" --app="%URL%" --user-data-dir="%PROFILE%" --no-first-run --no-default-browser-check
exit /b 0
:plainBrowser
start "" "%URL%"
timeout /t 5 >nul
