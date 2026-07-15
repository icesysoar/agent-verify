@echo off
chcp 65001 >nul
title Agent Verify Dashboard v2

cd /d "%~dp0"

echo.
echo ============================================
echo   Agent Verify Dashboard v2
echo ============================================
echo.
echo   启动测试中...
echo   跑完 18 条用例后在浏览器打开:
echo.
echo       http://localhost:19999
echo.
echo   左侧 Chat 标签页可与 AI 对话分析报告
echo   35B 模型首次回复约需 10-15 秒
echo ============================================
echo.

C:\Users\Soara\.workbuddy\binaries\python\versions\3.13.12\python.exe run.py --dashboard --cases "%~dp0tests\happy_path.json" "%~dp0tests\edge_cases.json" "%~dp0tests\browser.json" "%~dp0tests\browser_security.json" "%~dp0tests\dashboard.json" --verbose

pause
