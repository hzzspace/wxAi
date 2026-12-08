@echo off
chcp 936 >nul
setlocal
cd /d "%~dp0"
title wxAi 启动器

:menu
cls
echo ==========================================
echo    wxAi 智能客服 . 启动器
echo ==========================================
echo    1. 启动全部服务（后端/知识库/控制台/校准）
echo    2. 全部 + agent（dry-run，需微信已登录）
echo    3. 全部 + agent（LIVE 真实发送）
echo    4. 停止全部
echo    5. 查看状态
echo    0. 退出
echo ==========================================
set /p "c=请输入编号: "

if "%c%"=="1" goto start
if "%c%"=="2" goto start_agent
if "%c%"=="3" goto start_live
if "%c%"=="4" goto stop
if "%c%"=="5" goto status
if "%c%"=="0" exit /b 0
goto menu

:start
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-all.ps1"
goto done

:start_agent
echo.
echo 提示：请确认微信已登录，并已点开「固件群」。
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-all.ps1" -WithAgent
goto done

:start_live
echo.
echo [警告] LIVE 模式会真实发送微信消息！
echo        请确认：群白名单正确、校准已保存、限速已确认。
set /p "ok=确认继续? (y/N): "
if /i not "%ok%"=="y" goto menu
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-all.ps1" -WithAgent -Live
goto done

:stop
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-all.ps1" -Stop
goto done

:status
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start-all.ps1" -Status
goto done

:done
echo.
pause
goto menu
