import os, tempfile, unittest
from app.places import candidates, seen_under

ROOT = """1 0 0:50 / / rw - overlay overlay rw
2 1 259:2 / /host ro - ext4 /dev/a rw
3 2 0:40 / /host/NAS ro - zfs NAS rw
4 2 0:41 / /host/NAS/Photos ro - zfs NAS/Photos rw
5 1 259:2 /home/me/my\\040hub/plain /plain rw - ext4 /dev/a rw
"""


class Places(unittest.TestCase):
    def test_from_mount_table(self):
        self.assertEqual(candidates("/host", "/plain", ROOT), ["/host/home/me/my hub/plain"])
        nas = ROOT.replace("259:2 /home/me/my\\040hub/plain /plain", "0:40 /backups/plain /plain")
        self.assertEqual(candidates("/host", "/plain", nas), ["/host/NAS/backups/plain"])
        whole = ROOT.replace("259:2 /home/me/my\\040hub/plain /plain", "0:41 / /plain")
        self.assertEqual(candidates("/host", "/plain", whole), ["/host/NAS/Photos"])
        self.assertEqual(candidates("/host", "/plain/1", nas), ["/host/NAS/backups/plain/1"])
        self.assertEqual(candidates("/host/home", "/plain", nas), [])
        other = ROOT.replace("259:2 /home/me/my\\040hub/plain /plain", "8:1 / /plain")
        self.assertEqual(candidates("/host", "/plain", other), [])

    def test_real_folder(self):
        t = os.path.realpath(tempfile.mkdtemp())
        os.makedirs(f"{t}/host/a/plain")
        self.assertEqual(seen_under(f"{t}/host", f"{t}/host/a/plain"), [f"{t}/host/a/plain"])
        self.assertEqual(seen_under(f"{t}/host/a/plain", f"{t}/host"), [])
        self.assertEqual(seen_under(f"{t}/host", f"{t}/nope"), [])
