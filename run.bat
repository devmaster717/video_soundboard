@echo off
REM Run the app directly from source (no build). Requires Python + dependencies.
REM First time: run `pip install -r requirements.txt` and install VLC 64-bit.

python soundboard.py %*
if errorlevel 1 pause
