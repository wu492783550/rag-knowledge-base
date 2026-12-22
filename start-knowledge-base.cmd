@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-knowledge-base.ps1"
set "RAG_START_EXIT=%ERRORLEVEL%"
if not "%RAG_START_EXIT%"=="0" pause
exit /b %RAG_START_EXIT%
