@echo off
setlocal DisableDelayedExpansion
echo Chat Bridge - one-time setup for this Windows account
echo This checks your existing device or assigned ZIP, adds Codex guidance,
echo and enables desktop notifications. Notifications may use Codex turns.
echo No messages or board updates are sent. Press Ctrl+C to cancel.
pause
if "%~1"=="" (
  "%~dp0bridge-setup.exe" install
) else (
  "%~dp0bridge-setup.exe" install "%~f1"
)
if errorlevel 1 echo Setup incomplete. Read START HERE.txt. Do not replace your keys.
pause
