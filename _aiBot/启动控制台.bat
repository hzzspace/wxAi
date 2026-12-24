@echo off
chcp 65001 >nul
cd /d "%~dp0"
title wxAi aiBot
set "PY=D:\python\python.exe"
if not exist "%PY%" set "PY=python"
echo Starting wxAi aiBot on http://127.0.0.1:8118 ...
"%PY%" -m aibot
pause
