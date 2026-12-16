@echo off
rem Doppio clic per avviare la dashboard (prima esecuzione: installa tutto, qualche minuto).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\avvia.ps1" %*
pause
