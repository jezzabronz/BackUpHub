"""The photo timeline."""
import io, os, subprocess, sys, time, unittest
import pillow_heif
from PIL import Image
from app import photos
from tests.test_e2e import E2E as EndToEndTestCase


pillow_heif.register_heif_opener()


def jpeg(size=(900, 600), color=(200, 30, 30), kind="JPEG", **more):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, kind, **more)
    return out.getvalue()


class Parts(unittest.TestCase):
    def test_dates(self):
        day = lambda at: time.strftime("%Y-%m-%d", time.localtime(at))
        old = time.mktime((2024, 5, 5, 8, 0, 0, 0, 0, -1))
        for name, want in (("IMG_20190714_101500.jpg", "2019-07-14"), ("2019-07-14 10.15.00.jpg", "2019-07-14"), ("PXL_20210102_101112345.jpg", "2021-01-02"), ("WhatsApp Image 2020-02-30.jpg", "2024-05-05"),
                           ("DSC01234.jpg", "2024-05-05"), ("120190714.jpg", "2024-05-05"), ("20991231.jpg", "2024-05-05"), ("2019-0714.jpg", "2024-05-05")):
            self.assertEqual(day(photos.taken("/x/" + name, old)), want, name)
        self.assertEqual(photos.taken("/IMG_20240505.jpg", old), old)  # with the time of day
        self.assertTrue(photos.wanted("/a/b.JPG") and photos.wanted("/a/b.arw"))
        self.assertFalse(any(photos.wanted(p) for p in ("/a/b.txt", "/a/.cache/b.jpg", "/a/x.lrdata/b.jpg", "/a/thumbnails/b.jpg", "/a/jpg")))

    def test_merge(self):
        got = photos.merge({"/a.jpg": ("s2", 2000), "/n.txt": ("s2", 1)}, {"/a.jpg": ("s1", 1), "/b.jpg": ("s1", 3000), "/c.jpg": ("s1", 0)}, {"/b.jpg": 9000, "/c.jpg": 8000})
        self.assertEqual([(p["path"], p["snapshot"], p["taken"], p["deleted"]) for p in got], [("/c.jpg", "s1", 8000, 8000), ("/b.jpg", "s1", 3000, 9000), ("/a.jpg", "s2", 2000, None)])

    def small(self, name, data, side=200):
        made = photos.Thumbs().get((name,), name, side, lambda: iter([data]))
        return made and Image.open(io.BytesIO(made))

    def test_thumbnails(self):
        self.assertEqual(self.small("a.jpg", jpeg()).size, (200, 133))
        turned = Image.Exif()
        turned[0x0112] = 6
        self.assertEqual(self.small("a.jpg", jpeg(exif=turned)).size, (133, 200))  # as the camera was held
        self.assertEqual(self.small("a.heic", jpeg(kind="HEIF")).size, (200, 133))
        # A raw file with a tiny and a full picture inside.
        raw = b"II*\0" + os.urandom(5000) + jpeg((100, 66)) + os.urandom(999) + jpeg((1600, 1066), (0, 200, 0)) + os.urandom(50_000)
        made = self.small("a.arw", raw)
        self.assertIn(made.size, ((200, 133), (200, 134)))
        self.assertGreater(made.getpixel((50, 50))[1], 150)
        for bad in (b"", b"no photo", jpeg()[:300], b"<svg/>"):
            self.assertIsNone(self.small("a.jpg", bad))
        self.assertIsNone(self.small("a.arw", os.urandom(1000)))
        # A tiny file that unpacks to an enormous picture.
        bomb = io.BytesIO()
        Image.new("1", (30000, 30000)).save(bomb, "PNG")
        self.assertIsNone(self.small("a.png", bomb.getvalue()))

    def test_it_gives_up_its_rights(self):
        import app
        code = open(os.path.join(os.path.dirname(app.__file__), "thumb.py")).read().replace("    picture = None\n", "    sys.stderr.write(str(os.getuid()))\n    picture = None\n", 1)
        p = subprocess.run([sys.executable, "-I", "-c", code, "100", "plain"], input=jpeg(), capture_output=True)
        self.assertEqual((p.returncode, p.stderr), (0, b"65534"))

    def test_memory_is_limited(self):
        thumbs, asked = photos.Thumbs(most=30_000), []
        for i in (1, 2, 3, 1):
            thumbs.get((i,), "a.jpg", 200, lambda: asked.append(i) or iter([jpeg(color=(i, i, i))]))
        self.assertEqual(asked, [1, 2, 3])
        for i in range(60):
            thumbs.kept[i] = b"x" * 1000
            thumbs.size += 1000
        thumbs.get((99,), "a.jpg", 200, lambda: iter([jpeg()]))
        self.assertLessEqual(thumbs.size, 30_000)


class Albums(EndToEndTestCase):
    def album(self, kind):
        self.pair()
        for name, at in (("IMG_20190714.jpg", 1.6e9), ("walk.jpg", time.mktime((2021, 3, 9, 9, 0, 0, 0, 0, -1))), ("gone.jpg", time.mktime((2021, 3, 2, 9, 0, 0, 0, 0, -1)))):
            with open(f"{self.t}/host/docs/{name}", "wb") as f:
                f.write(jpeg())
            os.utime(f"{self.t}/host/docs/{name}", (at, at))
        jid = self.ok(self.c.post("/client/jobs", json={"name": "Pics", "kind": kind, "paths": ["/docs"]}))["id"]
        first = self.run_job(jid)["snapshot"]
        os.remove(f"{self.t}/host/docs/gone.jpg")
        time.sleep(1.1)
        last = self.run_job(jid)["snapshot"]
        client = self.ok(self.s.get("/server"))["clients"][0]
        places = [(self.c, f"/client/sources/{jid}")]
        if kind == "encrypted":
            self.assertEqual(self.s.get(f"/server/sources/{client['id']}/photos").status_code, 423)
        else:
            places.append((self.s, f"/server/sources/{client['id']}.{client['readable'][0]['id']}"))
        for c, src in places:
            self.assertEqual(self.ok(c.get(f"{src}/photos"))["months"], [["2021-03", 2], ["2019-07", 1]])
            got = self.ok(c.get(f"{src}/photos", params={"month": "2021-03"}))["photos"]
            self.assertEqual([(p["path"], p["snapshot"] == last, bool(p["deleted"])) for p in got], [("/docs/walk.jpg", True, False), ("/docs/gone.jpg", False, True)])
            for p in got:
                r = c.get(f"{src}/{p['snapshot']}/thumb", params={"path": p["path"]})
                self.assertEqual((r.status_code, r.headers["content-type"]), (200, "image/jpeg"), r.text[:200])
                self.assertEqual(Image.open(io.BytesIO(r.content)).size, (320, 213))
            self.assertEqual(c.get(f"{src}/{last}/thumb", params={"path": "/etc/passwd"}).status_code, 415)
            self.assertIn(c.get(f"{src}/{last}/thumb", params={"path": "/docs/../x.jpg"}).status_code, (400, 404, 415))
            self.assertEqual(c.get(f"{src}/photos", params={"month": "x"}).status_code, 422)
        self.assertNotEqual(first, last)

    def test_album_encrypted(self):
        self.album("encrypted")

    def test_album_compact(self):
        self.album("compact")

    def test_album_readable(self):
        self.album("readable")


# Only the helpers of the other tests are wanted here, not the tests themselves.
for name in dir(EndToEndTestCase):
    if name.startswith("test_") and name not in vars(Albums):
        setattr(Albums, name, None)
del EndToEndTestCase
