@echo off
setlocal
python "%~dp0video_subtitle_cli.py" %*
endlocal & exit /b %errorlevel%
