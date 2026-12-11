@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist venv (
  echo Virtual environment үүсгэж байна...
  python -m venv venv
)
venv\Scripts\python -m pip install -q -r requirements.txt
echo.
echo Сайт http://127.0.0.1:5000 дээр ажиллаж байна. Зогсоохдоо Ctrl+C дар.
start http://127.0.0.1:5000
venv\Scripts\python app.py
pause
