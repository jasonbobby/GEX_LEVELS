@echo off
rem Same as start.bat, plus phone access (home Wi-Fi or Tailscale) with an access code.
call "%~dp0start.bat" --phone %*
