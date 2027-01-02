"""The parts of a whole-machine restore that need no disk. tests/rescue.sh does the real thing."""
import unittest
from app import leaveout, rescue


class Rescue(unittest.TestCase):
    def test_list_of_disks(self):
        old = ("# a comment\nUUID=a / btrfs subvol=@ 0 1\nUUID=b /boot/efi vfat umask=0077 0 1\nUUID=c /boot ext4 defaults 0 2\n/dev/sda5 none swap sw 0 0\nUUID=d /VirtualMachines auto defaults 0 0\n"
               "//nas/x /NAS/x cifs nofail,credentials=/root/c 0 0\ntmpfs /tmp tmpfs size=1G 0 0\n/a /b none bind 0 0\nUUID=e /my\\040disk ext4 defaults\n")
        new, notes = rescue.new_fstab(old, "R", "E", True)
        self.assertEqual([l for l in new.splitlines() if not l.startswith("#")], [
            "UUID=R / ext4 errors=remount-ro 0 1", "UUID=d /VirtualMachines auto defaults,nofail,x-systemd.device-timeout=15s 0 0", "//nas/x /NAS/x cifs nofail,credentials=/root/c 0 0",
            "tmpfs /tmp tmpfs size=1G 0 0", "/a /b none bind,nofail,x-systemd.device-timeout=15s 0 0", "UUID=e /my\\040disk ext4 defaults,nofail,x-systemd.device-timeout=15s 0 0",
            "UUID=E /boot/efi vfat umask=0077,nofail 0 1", "/swapfile none swap sw 0 0"])
        self.assertEqual(len(notes), 3)
        self.assertNotIn("/swapfile", rescue.new_fstab(old, "R", "E", False)[0])

    def test_other_disks_are_left_out(self):
        line = lambda point, kind: f"36 35 98:0 / {point} rw,noatime master:1 - {kind} /dev/x rw"
        info = "\n".join(line(*x) for x in (("/", "overlay"), ("/host", "ext4"), ("/host/boot/efi", "vfat"), ("/host/home", "ext4"), ("/host/NAS", "zfs"), ("/host/NAS/Photos", "zfs"), ("/host/VirtualMachines", "ext4"),
                                            ("/host/proc", "proc"), ("/host/mnt/usb", "ext4"), ("/host/home/me/remote", "fuse.sshfs"), ("/host/my\\040disk", "xfs"), ("/data", "ext4")))
        self.assertEqual(rescue.other_disks("/host", info), ["/NAS", "/VirtualMachines", "/home/me/remote", "/my disk"])

    def test_half_a_machine_is_a_failure(self):
        self.assertTrue(rescue.nearly_all([995, 1000], "lchown /x: operation not permitted"))
        self.assertFalse(rescue.nearly_all([500, 1000], "connection reset"))
        self.assertFalse(rescue.nearly_all([999, 1000], "write: No space left on device"))
        self.assertFalse(rescue.nearly_all([0, 0], "Lost the connection part-way"))  # folders do not tell how far they came

    def test_what_is_left_out(self):
        out = leaveout.matcher(rescue.LEAVE_OUT)
        for p in ("/proc/1", "/var/lib/docker/overlay2", "/tmp/x", "/swapfile"):
            self.assertTrue(out(p, True), p)
        for p in ("/proc", "/tmp", "/var/lib/docker/volumes", "/home/me/tmp/x", "/boot/vmlinuz-6", "/usr/lib/docker/image", "/boot/efi"):
            self.assertFalse(out(p, True), p)
