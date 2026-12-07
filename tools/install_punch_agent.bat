@echo off
rem Starts the punch agent now and every time this Windows user signs in.
cd /d "%~dp0"
if not exist punch_agent.ini (echo punch_agent.ini is missing. See the top of office_punch_agent.py & pause & exit /b 1)
where pythonw >nul 2>nul || (echo Python is not installed. Get it from python.org and tick "Add to PATH". & pause & exit /b 1)
set "LINK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\uma_punch_agent.bat"
> "%LINK%" echo start "" pythonw "%~dp0office_punch_agent.py" --watch 30
call "%LINK%"
echo Punch agent installed and running. Check punch_agent.log in a minute.
pause
