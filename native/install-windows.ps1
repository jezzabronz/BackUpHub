# Downloads the BackUpHub installer and opens it. In PowerShell:
#   irm https://raw.githubusercontent.com/jezzabronz/BackUpHub/main/native/install-windows.ps1 | iex
$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'
$setup = Join-Path $env:TEMP 'BackUpHub-Setup.exe'
Invoke-WebRequest -UseBasicParsing 'https://github.com/jezzabronz/BackUpHub/releases/latest/download/BackUpHub-Setup.exe' -OutFile $setup
Start-Process $setup
