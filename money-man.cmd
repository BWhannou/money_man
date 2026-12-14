@echo off
rem Starts Money Man from its virtual environment (kept outside Dropbox).
"%LOCALAPPDATA%\venvs\money_man\Scripts\money-man.exe"
if errorlevel 1 pause
