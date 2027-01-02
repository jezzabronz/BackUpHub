# The rescue stick: BackUpHub itself on a small Debian that starts from USB. Built by rescue/build.sh.
ARG APP=backuphub:dev
FROM ${APP} AS system
RUN sed -i 's/^Components: main$/Components: main non-free-firmware/' /etc/apt/sources.list.d/debian.sources && apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends linux-image-amd64 live-boot systemd-sysv systemd-resolved udev kmod iproute2 iputils-ping \
    gdisk parted dosfstools e2fsprogs xfsprogs util-linux fdisk grub2-common grub-pc-bin grub-efi-amd64-bin firmware-realtek firmware-bnx2 firmware-bnx2x firmware-misc-nonfree \
 && apt-get clean && rm -rf /var/lib/apt/lists/* /usr/share/doc /usr/share/man
COPY rescue/screen.sh /usr/local/bin/screen
COPY rescue/backuphub.service rescue/screen.service /etc/systemd/system/
RUN chmod 755 /usr/local/bin/screen && printf '[Match]\nName=en* eth*\n[Network]\nDHCP=yes\n' > /etc/systemd/network/cable.network \
 && systemctl enable systemd-networkd systemd-resolved backuphub screen && systemctl mask getty@tty1 serial-getty@ttyS0 && passwd -l root \
 && systemctl set-default multi-user.target && rm -f /etc/machine-id && touch /etc/machine-id \
 && mkdir -p /out/live /out/boot/grub && mv /boot/vmlinuz-* /out/live/vmlinuz && mv /boot/initrd.img-* /out/live/initrd

FROM debian:bookworm-slim AS stick
RUN apt-get update && apt-get install -y --no-install-recommends squashfs-tools xorriso mtools grub-common grub-pc-bin grub-efi-amd64-bin && rm -rf /var/lib/apt/lists/*
COPY --from=system / /system
COPY rescue/grub.cfg /iso/boot/grub/grub.cfg
RUN mv /system/out/live /iso/live && rm -rf /system/out && echo rescue > /system/etc/hostname \
 && printf '127.0.0.1 localhost rescue\n::1 localhost\n' > /system/etc/hosts && ln -sf /run/systemd/resolve/stub-resolv.conf /system/etc/resolv.conf \
 && mksquashfs /system /iso/live/filesystem.squashfs -comp zstd -Xcompression-level 15 -noappend -quiet && rm -rf /system \
 && grub-mkrescue -o /backuphub-rescue.iso /iso -- -volid BACKUPHUB_RESCUE && rm -rf /iso
