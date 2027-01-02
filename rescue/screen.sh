#!/bin/bash
# Shows where to go, on the screen and on a serial port if there is one.
last=
while true; do
  where=$(ip -4 -o addr show scope global 2>/dev/null | awk '$2 !~ /^(docker|tailscale)/ {sub("/.*","",$4); print "https://" $4 ":8443"}' | head -3)
  code=$(cat /run/backuphub/setup-code 2>/dev/null)
  if [ -z "$where" ]; then text="Waiting for the network. Connect this machine to your router with a cable."
  else text="On another computer or a phone, open:

    $where

The browser warns about the certificate. That is normal: this machine made it itself."
    [ -n "$code" ] && text="$text

Setup code:  $code"; fi
  text="BackUpHub rescue

$text

Nothing on this machine's disks is changed until you choose to."
  if [ "$text" != "$last" ]; then
    printf '\033c\n%s\n' "$text" > /dev/tty1 2>/dev/null
    printf '\n%s\n' "$text" > /dev/ttyS0 2>/dev/null
    last=$text
  fi
  sleep 2
done
