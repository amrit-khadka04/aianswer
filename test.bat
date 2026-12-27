@echo off
title AI Interview Assistant - Local Test Mode
echo Starting offline local test mode...
echo This uses sample questions and does not use your microphone, API key, or network.
python main.py --test-mode
if errorlevel 1 (
    echo.
    echo [ERROR] The local test failed to start.
    pause
)
