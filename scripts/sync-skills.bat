@echo off
chcp 65001 > nul
title agent-verify Sync

set SRC=%~dp0..\.workbuddy\skills\agent-verify\SKILL.md
if not exist "%SRC%" set SRC=%~dp0..\..\..\..\..\..\..\.workbuddy\skills\agent-verify\SKILL.md
if not exist "%SRC%" set SRC=C:\Users\Soara\.workbuddy\skills\agent-verify\SKILL.md

echo ========================================
echo  agent-verify Skill Sync v1.0
echo ========================================
echo Source: %SRC%
echo.

if not exist "%SRC%" (
    echo [FAIL] SKILL.md not found!
    pause
    exit /b 1
)

:: AIproject-team 主仓
if exist "E:\WorkBuddy\AIproject-team" (
    copy /Y "%SRC%" "E:\WorkBuddy\AIproject-team\skills\agent-verify\SKILL.md" >nul 2>&1
    echo [OK] AIproject-team 主仓
) else (
    echo [--] AIproject-team 主仓 (not found)
)

:: WorkBuddy
if exist "C:\Users\Soara\.workbuddy" (
    if not exist "C:\Users\Soara\.workbuddy\skills\agent-verify" mkdir "C:\Users\Soara\.workbuddy\skills\agent-verify" >nul 2>&1
    copy /Y "%SRC%" "C:\Users\Soara\.workbuddy\skills\agent-verify\SKILL.md" >nul 2>&1
    echo [OK] WorkBuddy
) else (
    echo [--] WorkBuddy (not found)
)

:: Trae Work
if exist "C:\Users\Soara\.trae-cn" (
    if not exist "C:\Users\Soara\.trae-cn\skills\agent-verify" mkdir "C:\Users\Soara\.trae-cn\skills\agent-verify" >nul 2>&1
    copy /Y "%SRC%" "C:\Users\Soara\.trae-cn\skills\agent-verify\SKILL.md" >nul 2>&1
    echo [OK] Trae Work
) else (
    echo [--] Trae Work (not found)
)

:: Marvis
set MARVIS_SKILL=%APPDATA%\Tencent\Marvis\User\oAN1i2TzMuy32C46IaNnW1xZk4Ck\workspace
if exist "%MARVIS_SKILL%" (
    if not exist "%MARVIS_SKILL%\skills\custom\agent-verify" mkdir "%MARVIS_SKILL%\skills\custom\agent-verify" >nul 2>&1
    copy /Y "%SRC%" "%MARVIS_SKILL%\skills\custom\agent-verify\SKILL.md" >nul 2>&1
    echo [OK] Marvis
) else (
    echo [--] Marvis (not found)
)

:: Qclaw
if exist "C:\Users\Soara\.qclaw" (
    if not exist "C:\Users\Soara\.qclaw\skills\agent-verify" mkdir "C:\Users\Soara\.qclaw\skills\agent-verify" >nul 2>&1
    copy /Y "%SRC%" "C:\Users\Soara\.qclaw\skills\agent-verify\SKILL.md" >nul 2>&1
    echo [OK] Qclaw
) else (
    echo [--] Qclaw (not found)
)

echo.
echo agent-verify - Agent验证体系 - 自动同步完成
timeout /t 3 >nul
