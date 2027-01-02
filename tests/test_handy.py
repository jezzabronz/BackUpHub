"""Search, speed limits, two-step sign-in, email and ntfy alerts, suggestions and forecasts."""
import datetime, http.server, os, shutil, socketserver, subprocess, tempfile, threading, time, unittest
from app import alerts, core, forecast, speed, suggest, twostep
from tests.test_e2e import E2E as EndToEndTestCase, PW


class SmallTestCase(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.t, True)


class Parts(SmallTestCase):
    def test_codes(self):
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # the example in RFC 6238
        for at, want in ((59, "287082"), (1111111109, "081804"), (20000000000, "353130")):
            self.assertEqual(twostep.code(secret, at // 30), want)
        self.assertEqual(twostep.matching(secret, "287 082", now=59 + 30), 1)
        self.assertIsNone(twostep.matching(secret, "287082", now=59 + 90))
        self.assertIsNone(twostep.matching(secret, "287082", after=1, now=59))  # used already
        self.assertIsNone(twostep.matching(secret, "é", now=59))
        rows = twostep.picture(twostep.address(secret, "x"))
        self.assertTrue(len(rows) > 20 and all(len(r) == len(rows) for r in rows))

    def test_hours(self):
        at = lambda h: datetime.datetime(2026, 1, 1, h)
        day, night = speed.Limit(enabled=True, mbit=8, always=False, start="08:00", end="22:00"), speed.Limit(enabled=True, mbit=8, always=False, start="22:00", end="06:00")
        self.assertEqual([day.rate(at(h)) for h in (7, 8, 21, 22)], [None, 1e6, 1e6, None])
        self.assertEqual([night.rate(at(h)) for h in (21, 22, 5, 6)], [None, 1e6, 1e6, None])
        self.assertEqual(speed.Limit(enabled=True, mbit=8).rate(at(3)), 1e6)
        self.assertIsNone(speed.Limit().rate())

    def test_shared_between_connections(self):
        b, started = speed.Bucket(lambda: 1e6), time.monotonic()
        threads = [threading.Thread(target=lambda: [b.take(50_000) for _ in range(10)]) for _ in range(4)]
        for x in threads:
            x.start()
        for x in threads:
            x.join()
        self.assertTrue(1.5 < time.monotonic() - started < 3)  # 2 MB at 1 MB/s, with a quarter of a second for free

    def test_forecast(self):
        day = 86400
        steady = [[d * day, 100 + d * 10] for d in range(20)]
        self.assertAlmostEqual(forecast.days_left(steady, 1290), 100, delta=1)
        self.assertIsNone(forecast.days_left(steady[:5], 1290))  # too soon to tell
        self.assertIsNone(forecast.days_left([[d * day, 500] for d in range(20)], 1000))
        self.assertIsNone(forecast.days_left([[d * day, 500 - d] for d in range(20)], 1000))
        jump = [[d * day, (10 if d < 15 else 100_000) + d * 10] for d in range(20)]  # one big first backup
        self.assertGreater(forecast.days_left(jump, 200_000), 2500)
        weekly = [[d * day, 1000 + d // 7 * 70] for d in range(29)]
        self.assertTrue(forecast.days_left(weekly, 2280) is None or forecast.days_left(weekly, 2280) >= 90)
        self.assertEqual([forecast.words(d) for d in (None, 0.5, 1.2, 40, 150, 5000)], [None, "less than a day", "about 1 day", "about 40 days", "about 5 months", None])

    def test_suggestions(self):
        suggest.SMALLEST = 1000
        for name in ("app/node_modules/x/a.js", "app/src/main.js", "deep/plex/Plex Media Server/Cache/b", "deep/Cache/keep", "tagged/c", "skipped/node_modules/d", "odd[1]/thing/e"):
            p = f"{self.t}/home/{name}"
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(b"x" * 9000)
        for d in ("tagged", "odd[1]/thing"):
            with open(f"{self.t}/home/{d}/CACHEDIR.TAG", "wb") as f:
                f.write(suggest.TAG + b"\n")
        os.symlink("/", f"{self.t}/home/loop")
        found, whole = suggest.look(self.t, [f"{self.t}/home"], ["/home/skipped"])
        self.assertTrue(whole)
        self.assertEqual({f["pattern"] for f in found}, {"node_modules", "/home/deep/plex/Plex Media Server/Cache", "/home/tagged"})
        self.assertEqual(next(f["files"] for f in found if f["pattern"] == "node_modules"), 1)
        # What was suggested is then really left out.
        again, _ = suggest.look(self.t, [f"{self.t}/home"], ["/home/skipped", *(f["pattern"] for f in found)])
        self.assertEqual(again, [])


class Messages(SmallTestCase):
    def setUp(self):
        super().setUp()
        self.db, self.got, self.now = core.DB(f"{self.t}/db"), [], [1_800_000_000.0]
        self.trouble = []
        self.a = alerts.Alerts(self.db, lambda: "attic", lambda: self.trouble, lambda: ["all well"])
        got = self.got

        class Ntfy(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append((self.headers["Title"], self.rfile.read(int(self.headers["Content-Length"])).decode(), self.headers.get("Authorization")))
                self.send_response(500 if self.path == "/broken" else 200)
                self.end_headers()

            def log_message(self, *_):
                pass

        class Mail(socketserver.StreamRequestHandler):
            def handle(self):
                self.wfile.write(b"220 hi\r\n")
                while line := self.rfile.readline():
                    word = line[:4].upper()
                    if word == b"DATA":
                        self.wfile.write(b"354 go\r\n")
                        text = b""
                        while (line := self.rfile.readline()) != b".\r\n":
                            text += line
                        got.append(("mail", text.decode(), None))
                    self.wfile.write(b"250 ok\r\n" if word != b"QUIT" else b"221 bye\r\n")
        self.servers = [socketserver.ThreadingTCPServer(("127.0.0.1", 0), h) for h in (Ntfy, Mail)]
        for s in self.servers:
            threading.Thread(target=s.serve_forever, daemon=True).start()
            self.addCleanup(s.server_close)
            self.addCleanup(s.shutdown)
        self.web, self.mail = (s.server_address[1] for s in self.servers)

    def use(self, **more):
        self.db.set("alerts", alerts.Settings(ntfy=dict(enabled=True, url=f"http://127.0.0.1:{self.web}/topic", token="tk"), **more).model_dump())

    def look(self, later=60):
        self.now[0] += later
        self.a.check(self.now[0])
        new = self.got[:]
        self.got.clear()
        return new

    def test_when_problems_are_told(self):
        self.use()
        self.trouble[:] = ["Storage is 85.1% full"]
        self.assertEqual(self.look(), [])  # it may be over in a moment
        title, text, auth = self.look()[0]
        self.assertEqual((title, text, auth), ("BackUpHub, attic: needs a look", "Storage is 85.1% full", "Bearer tk"))
        self.trouble[:] = ["Storage is 85.2% full"]
        self.assertEqual(self.look(), [])  # the same problem
        self.trouble.append("Backup Hōme failed")
        self.look()
        self.assertEqual([m[1] for m in self.look()], ["Backup Hōme failed"])
        self.assertEqual(len(self.look(90000)), 1)  # a day later, both again
        self.trouble.clear()
        self.look()
        fixed = self.look()
        self.assertEqual(len(fixed), 1)
        self.assertIn("No longer a problem", fixed[0][1])
        self.assertEqual(self.look(), [])

    def test_a_message_that_did_not_go_out_is_tried_again(self):
        self.db.set("alerts", alerts.Settings(ntfy=dict(enabled=True, url=f"http://127.0.0.1:{self.web}/broken")).model_dump())
        self.trouble[:] = ["x"]
        self.look()
        self.assertEqual([len(self.look()), len(self.look())], [1, 1])
        self.assertIn("500", self.a.errors["ntfy"])

    def test_mail_and_weekly_summary(self):
        s = alerts.Settings(email=dict(enabled=True, host="127.0.0.1", port=self.mail, security="none", sender="a@example.com", to="b@example.com, c@example.com"), weekly=True, day=6, hour=18)
        self.db.set("alerts", s.model_dump())
        sunday = datetime.datetime(2026, 3, 1, 18, 0)
        self.assertTrue(alerts.due(s, (sunday - datetime.timedelta(days=7)).timestamp(), sunday))
        self.assertFalse(alerts.due(s, sunday.timestamp() + 1, sunday + datetime.timedelta(days=6)))
        self.assertTrue(alerts.due(s, sunday.timestamp() - 9, sunday + datetime.timedelta(days=2)))  # it was off on Sunday
        self.db.set("alerts-week", sunday.timestamp() - 9)
        self.now[0] = sunday.timestamp()
        self.assertEqual([("all well" in m[1], "your week in backups" in m[1].replace("\n ", " ")) for m in self.look()], [(True, True)])
        self.assertEqual(self.look(), [])


class Handy(EndToEndTestCase):
    def search(self, kind):
        self.pair()
        for name in ("holiday/2019 Beach.jpg", "holiday/gone.txt", "other.txt"):
            os.makedirs(os.path.dirname(f"{self.t}/host/docs/{name}"), exist_ok=True)
            with open(f"{self.t}/host/docs/{name}", "w") as f:
                f.write(name)
        jid = self.ok(self.c.post("/client/jobs", json={"name": "Home", "kind": kind, "paths": ["/docs"]}))["id"]
        first = self.run_job(jid)["snapshot"]
        os.remove(f"{self.t}/host/docs/holiday/gone.txt")
        time.sleep(1.1)
        last = self.run_job(jid)["snapshot"]
        look = lambda c, src, q: self.ok(c.get(f"{src}/search", params={"q": q}))["files"]
        mine = f"/client/sources/{jid}"
        self.assertEqual([(f["path"], f["snapshot"], f["deleted"]) for f in look(self.c, mine, "beach 2019")], [("/docs/holiday/2019 Beach.jpg", last, None)])
        found = look(self.c, mine, "HOLIDAY txt")
        self.assertEqual([(f["path"], bool(f["deleted"])) for f in found], [("/docs/holiday/gone.txt", True)])
        self.assertEqual(self.c.get(f"{mine}/{found[0]['snapshot']}/download", params={"path": found[0]["path"]}).text, "holiday/gone.txt")
        self.assertEqual(look(self.c, mine, "nothing like it"), [])
        self.assertIn(self.c.get(f"{mine}/search", params={"q": " "}).status_code, (400, 422))
        client = self.ok(self.s.get("/server"))["clients"][0]
        if kind == "encrypted":
            self.assertEqual(self.s.get(f"/server/sources/{client['id']}/search", params={"q": "x"}).status_code, 423)
            self.assertEqual(len(look(self.c, "/client/sources/remote", "beach")), 1)
        else:
            self.assertEqual(len(look(self.s, f"/server/sources/{client['id']}.{client['readable'][0]['id']}", "beach")), 1)
        self.assertNotEqual(first, last)

    def test_search_encrypted(self):
        self.search("encrypted")

    def test_search_compact(self):
        self.search("compact")

    def test_search_readable(self):
        self.search("readable")

    def test_two_step(self):
        import httpx
        login = lambda **b: httpx.post("https://127.0.0.1:9444/api/login", verify=False, json=b)
        old = httpx.Client(base_url="https://127.0.0.1:9444/api", verify=False, cookies=dict(self.ok_login(login(password=PW))))
        self.assertEqual(old.get("/client").status_code, 200)
        self.assertEqual(self.c.post("/two-step/start", json={"password": "wrong"}).status_code, 401)
        secret = self.ok(self.c.post("/two-step/start", json={"password": PW}))["secret"]
        self.assertEqual(self.c.post("/two-step/finish", json={"code": "000000"}).status_code, 400)
        self.assertEqual(login(password=PW).status_code, 200)  # not on yet
        code = lambda ahead=0: twostep.code(secret, int(time.time() // 30) + ahead)
        spare = self.ok(self.c.post("/two-step/finish", json={"code": code()}))["spare"]
        self.assertEqual((old.get("/client").status_code, self.c.get("/client").status_code), (401, 200))  # others have to sign in again
        self.assertEqual(login(password=PW).status_code, 428)
        self.assertEqual(login(password="wrong password", code=code(1)).status_code, 401)
        self.assertEqual(login(password=PW, code="123456").status_code, 401)
        self.assertEqual(login(password=PW, code=code(1)).status_code, 200)
        self.assertEqual(login(password=PW, code=code(1)).status_code, 401)  # seen over someone's shoulder
        self.assertEqual(login(password=PW, code=spare[0].upper()).status_code, 200)
        self.assertEqual(login(password=PW, code=spare[0]).status_code, 401)
        self.assertEqual(self.ok(self.c.get("/two-step")), {"on": True, "spare": 7})
        self.assertEqual(self.c.post("/two-step/off", json={"password": PW, "code": "1"}).status_code, 401)
        self.ok(self.c.post("/two-step/off", json={"password": PW, "code": spare[1]}))
        self.assertEqual(login(password=PW).status_code, 200)
        # Guessing is slowed down, also for someone who has the password.
        secret = self.ok(self.c.post("/two-step/start", json={"password": PW}))["secret"]
        self.ok(self.c.post("/two-step/finish", json={"code": code()}))
        answers = []
        for _ in range(8):
            answers += [login(password=PW, code="000000").status_code, login(password=PW).status_code]
        self.assertIn(429, answers)

    def ok_login(self, r):
        self.assertEqual(r.status_code, 200, r.text)
        return r.cookies

    def test_speed_limit(self):
        # Programs never use a proxy for 127.0.0.1, so the server needs its real address here.
        here = subprocess.run(["hostname", "-i"], capture_output=True, text=True).stdout.split()[0]
        self.ok(self.s.put("/server/address", json={"address": here}))
        code = self.ok(self.s.post("/server/invites", json={"name": "home"}))["code"]
        self.ok(self.c.post("/client/pair", json={"code": code}))
        with open(f"{self.t}/host/docs/big.bin", "wb") as f:
            f.write(os.urandom(10_000_000))
        self.assertEqual(self.c.put("/client/speed", json={"enabled": True, "mbit": 0}).status_code, 422)
        self.ok(self.c.put("/client/speed", json={"enabled": True, "mbit": 16}))
        for kind in ("compact", "readable"):
            jid = self.ok(self.c.post("/client/jobs", json={"name": kind, "kind": kind, "paths": ["/docs"]}))["id"]
            started = time.time()
            self.assertEqual(self.run_job(jid)["status"], "ok")
            took = time.time() - started
            self.assertTrue(4.5 < took < 60, (kind, took))  # 10 MB at 2 MB/s, and a test restore. The upper one is only for getting stuck
        self.ok(self.c.put("/client/speed", json={"enabled": False}))
        os.rename(f"{self.t}/host/docs/big.bin", f"{self.t}/host/docs/big2.bin")
        started = time.time()
        self.assertEqual(self.run_job(jid)["status"], "ok")
        self.assertLess(time.time() - started, 4.5)

    def test_alert_settings(self):
        body = alerts.Settings(ntfy=dict(enabled=True, url="http://127.0.0.1:1/topic", token="sesame")).model_dump()
        self.ok(self.c.put("/alerts", json=body))
        shown = self.c.get("/alerts").text
        self.assertNotIn("sesame", shown)
        self.assertIn('"has_token":true', shown)
        self.assertEqual(self.c.post("/alerts/test").status_code, 502)
        body["ntfy"]["token"] = None
        self.ok(self.c.put("/alerts", json=body))
        self.assertIn('"has_token":true', self.c.get("/alerts").text)
        body["ntfy"]["url"] = "http://127.0.0.1:2/topic"  # a saved secret must not follow to another address
        self.ok(self.c.put("/alerts", json=body))
        self.assertIn('"has_token":false', self.c.get("/alerts").text)
        body["ntfy"]["url"] = "file:///etc/passwd"
        self.assertEqual(self.c.put("/alerts", json=body).status_code, 422)
        self.assertEqual(self.ok(self.c.post("/client/suggest", json={"paths": ["/docs"]})), {"ok": True})
        self.assertEqual(self.until(lambda: self.ok(self.c.get("/client/suggest")), lambda d: d["status"] != "running")["found"], [])


# Only the helpers of the other tests are wanted here, not the tests themselves.
for name in dir(EndToEndTestCase):
    if name.startswith("test_") and name not in vars(Handy):
        setattr(Handy, name, None)
del EndToEndTestCase
