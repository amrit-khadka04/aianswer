@echo off
setlocal enabledelayedexpansion
title AI Interview Assistant - Setup

echo ============================================================
echo  AI Interview Assistant - Windows Setup
echo ============================================================
echo.

:: ── Check Python ────────────────────────────────────────────────────────────
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found.
    echo         Download and install Python 3.9+ from https://python.org
    echo         Make sure to tick "Add Python to PATH" during installation.
    pause
    exit /b 1
)

for /f "tokens=2 delims= " %%v in ('python --version 2^>^&1') do set PYVER=%%v
echo [OK] Found Python %PYVER%

:: ── Upgrade pip ─────────────────────────────────────────────────────────────
echo.
echo Upgrading pip...
python -m pip install --upgrade pip --quiet
if errorlevel 1 (
    echo [WARN] Could not upgrade pip - continuing anyway.
)

:: ── Install dependencies ────────────────────────────────────────────────────
echo.
echo Installing dependencies...
echo   - groq           (Groq AI SDK)
echo   - pyaudiowpatch  (WASAPI loopback audio capture)
echo   - numpy          (audio processing)
echo.
python -m pip install groq pyaudiowpatch numpy
if errorlevel 1 (
    echo.
    echo [ERROR] Dependency installation failed.
    echo         Check your internet connection and try again.
    pause
    exit /b 1
)

echo.
echo ============================================================
echo  Setup complete!
echo.
echo  Next steps:
echo    1. Get a FREE Groq API key from https://console.groq.com
echo    2. Run run.bat to launch the app
echo    3. Click the Settings (gear) button and enter your API key
echo    4. Press "Start" to begin capturing and answering questions
echo ============================================================
echo.
pause
