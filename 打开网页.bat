@echo off
chcp 65001 >nul
title Unlimited-SVG
echo.
echo   打开 http://192.168.1.99:9030
echo.
start "" http://192.168.1.99:9030
timeout /t 2 >nul
