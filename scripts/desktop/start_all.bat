@echo off
chcp 65001 >nul
title Xianyu Ticket System - START
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_all.ps1"
echo.
echo Press any key to close this window. Services keep running.
pause >nul
