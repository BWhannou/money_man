@echo off
rem Starts Money Man in the default browser (http://localhost:8551), this computer only;
rem close this window to stop. Options are passed on, e.g. money-man-web.cmd --phone
"%LOCALAPPDATA%\venvs\money_man\Scripts\money-man-web.exe" %*
if errorlevel 1 pause
