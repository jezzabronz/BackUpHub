import os, tempfile, unittest
from app.places import candidates, seen_under

ROOT = """1 0 0:50 / / rw - overlay overlay rw
2 1 259:2 / /host ro - ext4 /dev/a rw
3 2 0:40 / /host/NAS ro - zfs NAS rw
4 2 0:41 / /host/NAS/Photos ro - zfs NAS/Photos rw
5 1 259:2 /home/me/my\\040hub/data /data rw - ext4 /dev/a rw
"""


class Places(unittest.TestCase):
    def test_from_mount_table(self):
        self.assertEqual(candidates("/host", "/data", ROOT), ["/host/home/me/my hub/data"])
        nas = ROOT.replace("259:2 /home/me/my\\040hub/data /data", "0:40 /backups/data /data")
        self.assertEqual(candidates("/host", "/data", nas), ["/host/NAS/backups/data"])
        whole = ROOT.replace("259:2 /home/me/my\\040hub/data /data", "0:41 / /data")
        self.assertEqual(candidates("/host", "/data", whole), ["/host/NAS/Photos"])
        self.assertEqual(candidates("/host", "/data/1", nas), ["/host/NAS/backups/data/1"])
        self.assertEqual(candidates("/host/home", "/data", nas), [])
        other = ROOT.replace("259:2 /home/me/my\\040hub/data /data", "8:1 / /data")
        self.assertEqual(candidates("/host", "/data", other), [])

    def test_real_folder(self):
        t = os.path.realpath(tempfile.mkdtemp())
        os.makedirs(f"{t}/host/a/data")
        self.assertEqual(seen_under(f"{t}/host", f"{t}/host/a/data"), [f"{t}/host/a/data"])
        self.assertEqual(seen_under(f"{t}/host/a/data", f"{t}/host"), [])
        self.assertEqual(seen_under(f"{t}/host", f"{t}/nope"), [])
