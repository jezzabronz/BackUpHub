#!/bin/bash
# Backs up a whole machine, loses it, and brings it back on an empty disk with the real rescue stick, in virtual machines.
# Then starts it with old and with new firmware. Needs QEMU, KVM, OVMF and sudo, so it runs on GitHub. Usage: tests/rescue.sh [IMAGE]
set -e; cd "$(dirname "$0")/.."; app=${1:-backuphub:dev}; w=$(mktemp -d -p "${RUNNER_TEMP:-/tmp}")
trap 'for f in "$w"/*.log; do echo "--- $f"; tail -c 7000 "$f" | tr -cd "\11\12\40-\176"; done; docker logs --tail 30 rescue-server; docker rm -f rescue-server rescue-client >/dev/null 2>&1; kill $(jobs -p) 2>/dev/null' ERR
bash rescue/build.sh "$app" & docker build -q -t backuphub:machine -f tests/Dockerfile.machine tests >/dev/null & wait %1 && wait %2
sudo mkdir -p "$w/machine"; id=$(docker create backuphub:machine true); docker export "$id" | sudo tar -x -C "$w/machine"; docker rm "$id" >/dev/null
sudo rm "$w/machine/.dockerenv"  # or the machine believes that it is a container, and uses no swap
echo kakapo | sudo tee "$w/machine/etc/marker" >/dev/null; echo machine | sudo tee "$w/machine/etc/hostname" >/dev/null
# A virtual machine sees this one as 10.0.2.2, and a server has one address, so this one has to answer to it as well.
sudo ip addr add 10.0.2.2/32 dev lo; mkdir "$w/server" "$w/client" "$w/storage"
docker run -d --name rescue-server --network host -e HUB_ROLE=server -e HUB_PORT=9443 -v "$w/server:/data" -v "$w/storage:/storage" "$app" >/dev/null
docker run -d --name rescue-client --network host -e HUB_ROLE=client -e HUB_PORT=9444 -v "$w/client:/data" -v "$w/machine:/host:ro" "$app" >/dev/null
truncate -s 16G "$w/disk"; uefi=(-drive "if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd")
vm() { sudo timeout "$1" qemu-system-x86_64 -enable-kvm -cpu host -smp 2 -m 3072 -display none -no-reboot -serial "file:$w/$2.log" -drive "file=$w/disk,format=raw,if=virtio,cache=unsafe" "${@:3}"; }
touch "$w/stick.log"; cp /usr/share/OVMF/OVMF_VARS_4M.fd "$w/vars"
vm 900 stick "${uefi[@]}" -drive "if=pflash,format=raw,file=$w/vars" -device qemu-xhci -drive "if=none,id=stick,format=raw,readonly=on,file=dist/backuphub-rescue.iso" -device usb-storage,drive=stick,bootindex=0 \
  -nic user,hostfwd=tcp:127.0.0.1:8843-:8443 & stick=$!
sudo chmod a+r "$w/stick.log"
docker run --rm --network host -v "$w:/w:ro" -v "$PWD/tests:/srv/tests:ro" --entrypoint python "$app" -W ignore tests/rescue_check.py
wait $stick || true
echo "starting the restored machine"
cp /usr/share/OVMF/OVMF_VARS_4M.fd "$w/vars2"
vm 150 uefi -snapshot "${uefi[@]}" -drive "if=pflash,format=raw,file=$w/vars2" -nic none
vm 150 bios -snapshot -nic none
sudo chmod a+r "$w"/*.log
for how in uefi bios; do line=$(tr -cd '\11\12\40-\176' < "$w/$how.log" | grep -o "MACHINE IS BACK.*"); echo "$how: $line"; [ "$line" = "MACHINE IS BACK: kakapo kea 640 ext4 swap 2 ${how^^} failed 0" ]; done
docker rm -f rescue-server rescue-client >/dev/null; echo "RESCUE CHECK PASSED"
