@echo off
REM Open CourseForge Studio on a made-up college: invented students, no Canvas,
REM no token. For learning it, or for showing it to a room.

cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 (
  py -3 -m courseforge practice --open
) else (
  python -m courseforge practice --open
)
pause
