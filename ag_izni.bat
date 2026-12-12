@echo off
title SayToHiToCam - Yerel Ag Izni
powershell -NoProfile -Command "try { if (-not (Get-NetFirewallRule -Name 'SayToHiToCam-LAN-5050' -ErrorAction SilentlyContinue)) { New-NetFirewallRule -Name 'SayToHiToCam-LAN-5050' -DisplayName 'SayToHiToCam local network' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 5050 -RemoteAddress LocalSubnet -Profile Any -ErrorAction Stop | Out-Null }; Write-Host 'Yerel ag izni hazir.' } catch { Write-Host 'Dosyaya sag tiklayip Yonetici olarak calistir secin.'; exit 1 }"
pause
