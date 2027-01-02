#!/bin/bash
# Installs the BackUpHub client, or updates it:
#   curl -fsSL https://raw.githubusercontent.com/jezzabronz/BackUpHub/main/native/install-mac.sh | sudo bash
# To remove it: the same line, ending in "sudo bash -s remove". The settings are kept.
set -e
[ "$(uname)" = Darwin ] && [ "$(id -u)" = 0 ] || { echo "Run this on a Mac, with sudo."; exit 1; }
program=/usr/local/backuphub; home="/Library/Application Support/BackUpHub"; plist=/Library/LaunchDaemons/io.github.jezzabronz.backuphub.plist
if [ "$1" != remove ] && [ -z "$BACKUPHUB_TAR" ] && [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" = 1 ]; then
  echo "BackUpHub is not ready for Macs with an Apple chip (M1 and later) yet. Nothing was changed."; exit 1
fi
launchctl bootout system "$plist" 2>/dev/null || true
if [ "$1" = remove ]; then rm -rf "$program" "$plist"; echo "BackUpHub is removed. Its settings are still in $home."; exit; fi
t=$(mktemp -d); trap 'rm -rf "$t"' EXIT
case "$(uname -m)" in arm64) arch=arm64;; *) arch=amd64;; esac
if [ -n "$BACKUPHUB_TAR" ]; then cp "$BACKUPHUB_TAR" "$t/client.tar.gz"; else
  curl -fsSL -o "$t/client.tar.gz" "https://github.com/jezzabronz/BackUpHub/releases/$([ -n "$BACKUPHUB_VERSION" ] && echo "download/v$BACKUPHUB_VERSION" || echo latest/download)/BackUpHub-mac-$arch.tar.gz"
fi
tar -xzf "$t/client.tar.gz" -C "$t" && [ -x "$t/backuphub/backuphub" ]
rm -rf "$program"; mkdir -p /usr/local; mv "$t/backuphub" "$program"; chown -R root:wheel "$program"
mkdir -p "$home"; chmod 700 "$home"  # the settings hold keys
cat > "$plist" <<P
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>io.github.jezzabronz.backuphub</string>
<key>ProgramArguments</key><array><string>$program/backuphub</string></array>
<key>EnvironmentVariables</key><dict><key>HUB_LOG</key><string>$home/log.txt</string></dict>
<key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
</dict></plist>
P
chmod 644 "$plist"; launchctl bootstrap system "$plist"
for _ in $(seq 60); do nc -z 127.0.0.1 8443 2>/dev/null && break; sleep 1; done
echo; echo "BackUpHub is running. Open https://localhost:8443 on this Mac. The browser warns about the certificate, because this Mac made it itself."
[ -f "$home/data/setup-code" ] && echo "Setup code: $(cat "$home/data/setup-code")"
echo "Then let it read your files: System Settings, Privacy & Security, Full Disk Access, and add $program/backuphub and $program/_internal/restic."
