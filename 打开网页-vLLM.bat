@echo off
chcp 65001 >nul
title Unlimited-SVG (vLLM 9040)
echo.
echo   正在检查 vLLM 网页服务 192.168.1.99:9040 ...
echo.
powershell -NoProfile -Command "try{$r=Invoke-WebRequest -Uri 'http://192.168.1.99:9040/health' -TimeoutSec 4 -UseBasicParsing; Write-Host '   服务正常' -ForegroundColor Green}catch{Write-Host '   连不上：可能 vLLM 没启动，或 33009 的 HF 服务占着显存' -ForegroundColor Yellow}"
echo.
start "" http://192.168.1.99:9040
timeout /t 2 >nul
