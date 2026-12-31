@echo off
title ALPHA 2 (keep this window open)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" %*
echo.
echo ALPHA 2 has stopped.
pause
