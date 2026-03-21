@echo off
title AI Interview Assistant
python main.py
if errorlevel 1 (
    echo.
    echo [ERROR] The app failed to start.
    echo         Run setup.bat first to install dependencies.
    pause
)
