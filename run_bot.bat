@echo off
cd /d %~dp0
if not exist .venv (python -m venv .venv)
call .venv\Scripts\activate
pip install -q -r requirements.txt
if not exist .env (copy .env.example .env & echo ضع التوكن في ملف .env ثم شغل الملف مرة ثانية & notepad .env & exit /b)
python main.py
pause
