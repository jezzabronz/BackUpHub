#!/bin/bash
# sudo bash /usr/local/backuphub/uninstall.sh
[ "$(id -u)" = 0 ] || { echo "Run this with sudo."; exit 1; }
launchctl bootout system/io.github.jezzabronz.backuphub 2>/dev/null
launchctl bootout "gui/$(stat -f %u /dev/console)/io.github.jezzabronz.backuphub.tray" 2>/dev/null
pkill -f '^/Applications/BackUpHub.app/Contents/MacOS/BackUpHub' 2>/dev/null
rm -rf /usr/local/backuphub /Applications/BackUpHub.app /Library/LaunchDaemons/io.github.jezzabronz.backuphub.plist /Library/LaunchAgents/io.github.jezzabronz.backuphub.tray.plist
pkgutil --forget io.github.jezzabronz.backuphub >/dev/null 2>&1
echo "BackUpHub is removed. Its settings are still in /Library/Application Support/BackUpHub."
