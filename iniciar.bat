@echo off
chcp 65001 >nul
cd /d "%~dp0"
python app.py
if errorlevel 1 (
  echo.
  echo Ocorreu um erro ao iniciar o sistema. Verifique se o Python esta instalado.
  pause
)
