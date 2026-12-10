@echo off
chcp 65001 >nul
title Xianyu Ticket System - STATUS
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0status.ps1"
echo.
echo Press any key to close this window.
pause >nul
