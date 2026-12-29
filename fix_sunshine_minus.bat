@echo off
rem Запускает fix_sunshine_minus.ps1 с правами администратора (появится запрос UAC)
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath 'powershell.exe' -Verb RunAs -ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-NoExit','-File','\"%~dp0fix_sunshine_minus.ps1\"'"
