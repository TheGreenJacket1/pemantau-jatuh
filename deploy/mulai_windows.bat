@echo off
REM Jalankan otomatis saat login: letakkan pintasan file ini di shell:startup. Memulai ulang bila berhenti.
cd /d "%~dp0.."
:ulang
call .venv\Scripts\activate.bat
python run.py
echo Program berhenti. Memulai ulang dalam 5 detik...
timeout /t 5 >nul
goto ulang
