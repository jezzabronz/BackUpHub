#!/bin/bash
# Installs the real installer on this Mac, looks at what it shows, updates it and removes it. For GitHub's machines.
set -e
pkg=$(ls dist/BackUpHub-mac-*.pkg); home="/Library/Application Support/BackUpHub"; mine="$HOME/Library/Application Support/BackUpHub"; app=/Applications/BackUpHub.app/Contents/MacOS/BackUpHub
mkdir -p screens
install() { sudo installer -pkg "$pkg" -target / || { tail -60 /var/log/install.log; exit 1; }; curl -skf https://127.0.0.1:8443/api/state; echo; }
count() { pgrep -f "^$app" | wc -l | tr -d ' '; }
install
[ "$(sudo stat -f %Lp "$home")" = 700 ]; [ "$(stat -f '%Lp %u' /usr/local/backuphub/web.crt)" = "644 0" ]
sleep 20; screencapture -x screens/window.png || true
cat "$mine"/*.txt || true
n=$(count); open -a /Applications/BackUpHub.app; sleep 8; m=$(count); ps ax | grep "[B]ackUpHub.app" || true
! ps axww | grep "[B]ackUpHub.app" | grep -q -- --code
echo "processes: $n, then $m"; [ "$n" -ge 2 ]; [ "$m" = "$n" ]
[ ! -e "$mine/setup-code" ]
install; sleep 5
sudo bash /usr/local/backuphub/uninstall.sh; sleep 2
[ ! -e /usr/local/backuphub ]; [ ! -e /Applications/BackUpHub.app ]; [ "$(count)" = 0 ]; sudo test -d "$home/data"
echo "MAC INSTALLER PASSED"
