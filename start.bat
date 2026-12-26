@echo off
rem Start Document Translator (see README.md).
rem NOTE: keep this file ASCII-only with CRLF line endings.
rem cmd.exe reads batch files in the console code page (e.g. Shift_JIS), so UTF-8
rem Japanese text here breaks the parsing and runs fragments of lines as commands.
setlocal
cd /d "%~dp0"

rem If the tool is already running, do not start a second server; just open the browser.
set "RUNNING="
for /f %%c in ('curl -s -o nul -w "%%{http_code}" http://127.0.0.1:8765/api/health 2^>nul') do set "RUNNING=%%c"
if "%RUNNING%"=="200" (
  echo Document Translator is already running. Opening the browser...
  start "" http://localhost:8765
  goto :eof
)

if not exist backend\.venv\Scripts\python.exe (
  echo [setup] Creating Python virtual environment...
  py -3 -m venv backend\.venv || goto :error
  backend\.venv\Scripts\python.exe -m pip install --upgrade pip || goto :error
  backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt || goto :error
)

rem Build the web UI when it is missing or older than its sources (see backend\build_ui.py).
backend\.venv\Scripts\python.exe backend\build_ui.py || goto :error

echo Starting Document Translator on http://localhost:8765 ...
echo To stop it, press Ctrl+C once in this window and wait a few seconds.
start "" cmd /c "timeout /t 3 /nobreak >nul & start http://localhost:8765"
rem --timeout-graceful-shutdown 3: the browser keeps a live connection for progress updates.
rem Without this option, Ctrl+C waits for that connection forever and the server does not stop.
backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8765 --timeout-graceful-shutdown 3 --http app.lingering:LingeringHTTPProtocol
goto :eof

:error
echo.
echo Failed to start. See the messages above.
pause
exit /b 1
