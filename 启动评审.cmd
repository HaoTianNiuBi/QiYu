@echo off
chcp 65001 >nul
cd /d "%~dp0"
"code\backend\.venv\Scripts\python.exe" -B -X utf8 "code\review\serve.py" start
set "review_exit=%errorlevel%"
if "%~1"=="" pause
exit /b %review_exit%
