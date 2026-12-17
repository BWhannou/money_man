@echo off
rem Starts Money Man in the default browser (http://localhost:8551); close this window to stop.
"%LOCALAPPDATA%\venvs\money_man\Scripts\money-man-web.exe"
if errorlevel 1 pause
