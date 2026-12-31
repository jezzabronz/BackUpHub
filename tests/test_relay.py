import hashlib, os, socket, subprocess, sys, tempfile, threading, time, unittest
from app import tunnel


class Relay(unittest.TestCase):
    def test_slow_ends_lose_nothing(self):
        """rsync gives the relay non-blocking pipes, and either end can be slower than the other."""
        path, data = f"{tempfile.mkdtemp()}/s", os.urandom(20_000_000)
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(path)
        listener.listen()
        (inr, inw), (outr, outw) = os.pipe(), os.pipe()
        os.set_blocking(inr, False)
        os.set_blocking(outw, False)
        p = subprocess.Popen([sys.executable, tunnel.RELAY, path], stdin=inr, stdout=outw)
        os.close(inr)
        os.close(outw)
        far, _ = listener.accept()
        got = {}

        def drain(name, read):
            time.sleep(0.5)  # let the other side fill up first
            h = hashlib.sha256()
            while chunk := read(65536):
                h.update(chunk)
            got[name] = h.hexdigest()

        def feed():
            time.sleep(0.5)  # nothing to read yet
            with os.fdopen(inw, "wb") as f:
                f.write(data)
        threads = [threading.Thread(target=drain, args=("up", far.recv)), threading.Thread(target=feed)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)
        down = threading.Thread(target=drain, args=("down", lambda n: os.read(outr, n)))
        down.start()
        far.sendall(data)
        far.close()
        down.join(20)
        self.assertEqual(p.wait(10), 0)
        self.assertEqual(got, dict.fromkeys(("up", "down"), hashlib.sha256(data).hexdigest()))
