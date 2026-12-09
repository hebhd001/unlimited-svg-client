@echo off
chcp 65001 >nul
title Image to SVG - Unlimited-SVG
if "%~1"=="" (
  echo.
  echo   Drag one or more image files onto this icon.
  echo   Or run in terminal:
  echo       python "%~dp0make_svg.py" your-image.png
  echo.
  pause
  exit /b 1
)
python "%~dp0make_svg.py" %*
echo.
pause
