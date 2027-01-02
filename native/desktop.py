"""The tray icon and the window on Windows and Mac. Backups do not need this: they run in the service.
BackUpHub            shows the window, and the icon if it is not there yet
BackUpHub --tray     only the icon, when somebody signs in to the computer
BackUpHub --window   only the window, which the icon starts
--code CODE          fills in the setup code, from the installer"""
import argparse
import hashlib
import html
import json
import os
import secrets
import ssl
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from multiprocessing.connection import Client, Listener

WINDOWS = os.name == "nt"
FROZEN = getattr(sys, "frozen", False)
PORT = int(os.environ.get("HUB_PORT", "8443"))
BASE = f"https://127.0.0.1:{PORT}"  # not "localhost", which can also be ::1, where the service does not listen
AGENT = "Mozilla/5.0 (BackUpHub desktop)"
here = os.path.dirname(os.path.abspath(__file__))


def certificate():
    """Written by the service into its own folder, which only administrators can change. Without this check, another
    user's program could take the port while the service is off and ask for the password."""
    if os.environ.get("HUB_CERT"):
        return os.environ["HUB_CERT"]
    return os.path.join(os.path.dirname(os.path.dirname(sys.executable)), "web.crt") if WINDOWS else "/usr/local/backuphub/web.crt"


def pem():
    with open(certificate()) as f:
        return f.read()


def ask(path, post=False):
    """Raises OSError if the service does not answer, or if it is not ours."""
    context = ssl.create_default_context(cadata=pem())
    context.check_hostname = False  # exactly this certificate, so the name adds nothing
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context))
    request = urllib.request.Request(BASE + path, data=b"" if post else None, headers={"X-BackUpHub": "tray"})
    with opener.open(request, timeout=10) as r:
        return json.load(r)


def folder():
    """This user's own, for the window's sign-in and for talking to a copy that runs already."""
    path = os.environ.get("HUB_DESKTOP") or (os.path.join(os.environ["LOCALAPPDATA"], "BackUpHub") if WINDOWS else os.path.expanduser("~/Library/Application Support/BackUpHub"))
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def shared_key():
    path = os.path.join(folder(), "key")
    try:
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as f:
            f.write(secrets.token_bytes(32))
    except FileExistsError:
        pass
    with open(path, "rb") as f:
        return f.read()


def address(name):
    if WINDOWS:
        return rf"\\.\pipe\BackUpHub-{name}-{hashlib.sha256(folder().lower().encode()).hexdigest()[:16]}"
    return os.path.join(folder(), name + ".sock")


def tell(name, text):
    """Passes a message to the copy that runs already. False if there is none."""
    try:
        with Client(address(name), authkey=shared_key()) as c:
            c.send_bytes(text.encode())
            return True
    except Exception:  # nobody there, or it is just closing
        return False


def listen(name, handle):
    if not WINDOWS and os.path.exists(address(name)):
        os.remove(address(name))  # left behind: tell() has just had no answer
    listener = Listener(address(name), authkey=shared_key())

    def work():
        while True:
            try:
                with listener.accept() as c:
                    handle(c.recv_bytes(200).decode())
            except Exception as e:
                print(f"Message not understood: {e!r}", flush=True)
                time.sleep(0.2)
    threading.Thread(target=work, daemon=True).start()


def command(*args):
    return [sys.executable, *args] if FROZEN else [sys.executable, os.path.abspath(__file__), *args]


# The window

def message_page(text):
    return f"<body style='font:16px system-ui;background:#111;color:#eee;display:grid;place-content:center;height:90vh;text-align:center'><p>{html.escape(text)}</p></body>"


def only_our_certificate(webview):
    """The web view does not know the service's own certificate. Accept that one and no other."""
    wanted = ssl.PEM_cert_to_DER_cert(pem())
    webview.settings["IGNORE_SSL_ERRORS"] = True  # asks the functions below
    if WINDOWS:
        from webview.platforms import edgechromium as edge

        def decide(self, _, args):
            given = ssl.PEM_cert_to_DER_cert(str(args.ServerCertificate.ToPemEncoding()).replace("\r", "").strip() + "\n")
            actions = edge.CoreWebView2ServerCertificateErrorAction
            args.set_Action(actions.AlwaysAllow if given == wanted else actions.Cancel)
        edge.EdgeChrome.on_certificate_error = decide
        return
    import AppKit
    import Security
    from webview.platforms import cocoa

    def answer(challenge, handler):
        trust = challenge.protectionSpace().serverTrust()
        if trust is None:
            return handler(AppKit.NSURLSessionAuthChallengePerformDefaultHandling, None)
        given = bytes(Security.SecCertificateCopyData(Security.SecTrustGetCertificateAtIndex(trust, 0)))
        if given == wanted:
            return handler(AppKit.NSURLSessionAuthChallengeUseCredential, AppKit.NSURLCredential.credentialForTrust_(trust))
        handler(AppKit.NSURLSessionAuthChallengeCancelAuthenticationChallenge, None)

    class OurDownloads(cocoa.BrowserView.DownloadDelegate):  # naming the protocol here would break the handlers
        def download_didReceiveAuthenticationChallenge_completionHandler_(self, download, challenge, handler):
            answer(challenge, handler)

        def download_decideDestinationUsingResponse_suggestedFilename_completionHandler_(self, download, response, name, handler):
            place = None
            try:
                if response.statusCode() != 200:
                    say("The file could not be downloaded. Open BackUpHub again and sign in, then try once more.")
                else:
                    place = save_as(str(name))
                    if place and os.path.exists(place):  # the question about replacing it has been answered
                        os.remove(place)
            except Exception:
                traceback.print_exc()  # macOS would hide it
                place = None
            try:
                handler(AppKit.NSURL.fileURLWithPath_(place) if place else None)
            except Exception:
                traceback.print_exc()
                raise

        def download_didFailWithError_resumeData_(self, download, error, data):
            if error.code() != -999:  # cancelled
                say(f"The download stopped: {error.localizedDescription()}")

    class OurPages(cocoa.BrowserView.BrowserDelegate):
        def webView_didReceiveAuthenticationChallenge_completionHandler_(self, view, challenge, handler):
            answer(challenge, handler)

        def webView_decidePolicyForNavigationResponse_decisionHandler_(self, view, response, handler):
            # The original fetches files over a new connection, without the sign-in and without our certificate.
            kind = (response.response().allHeaderFields().objectForKey_("Content-Disposition") or "") if hasattr(response.response(), "allHeaderFields") else ""
            handler(2 if str(kind).lower().startswith("attachment") or not response.canShowMIMEType() else 1)  # 2: download, 1: show

        def webView_navigationResponse_didBecomeDownload_(self, view, response, download):
            self.webView_navigationAction_didBecomeDownload_(view, response, download)

    cocoa.BrowserView.DownloadDelegate = OurDownloads
    cocoa.BrowserView.BrowserDelegate = OurPages


def save_as(name):
    """Asks where to put a download on a Mac. None if that was cancelled."""
    import AppKit
    import Foundation
    panel = AppKit.NSSavePanel.savePanel()
    panel.setDirectoryURL_(Foundation.NSURL.fileURLWithPath_(os.path.expanduser("~/Downloads")))
    panel.setNameFieldStringValue_(name)
    return panel.URL().path() if panel.runModal() == 1 else None


def say(text):
    import AppKit
    alert = AppKit.NSAlert.alloc().init()
    alert.setMessageText_("BackUpHub")
    alert.setInformativeText_(text)
    alert.runModal()


def page(code=""):
    return f"{BASE}/?{time.time_ns()}" + (f"#setup={code}" if code.isalnum() else "")  # a new address, so that it loads again


def show_window(code="", ready=None):
    """Returns when the window is closed. ready(window) is called in a thread of its own once the page is there."""
    if tell("window", "show " + code):
        return
    import webview
    webview.settings["ALLOW_DOWNLOADS"] = True
    screen = webview.screens[0]
    window = webview.create_window("BackUpHub", html=message_page("Starting..."), width=min(1240, int(screen.width * 0.92)), height=min(860, int(screen.height * 0.85)), min_size=(420, 480), text_select=True, background_color="#111111")

    def handle(text):
        window.restore()
        window.show()
        if code := text.removeprefix("show").strip():
            window.load_url(page(code))
    listen("window", handle)

    for _ in range(30):  # right after installing, the service needs a moment to make its certificate
        if os.path.exists(certificate()):
            break
        time.sleep(1)
    else:
        window.html = message_page("The BackUpHub service has not started. Restart the computer, or install BackUpHub again.")
        return webview.start()
    only_our_certificate(webview)

    def begin():
        began, told = time.monotonic(), False
        while True:
            try:
                ask("/api/state")
                break
            except (OSError, ValueError):  # the computer may have just started
                if not told and time.monotonic() - began > 15:
                    told = True
                    window.load_html(message_page("The BackUpHub service is not running. Restart the computer, or install BackUpHub again. This window continues by itself once it is there."))
                time.sleep(1)
        window.load_url(page(code))
        if ready:
            ready(window)
    webview.start(begin, user_agent=AGENT, private_mode=False, storage_path=os.path.join(folder(), "window"))


# The icon

COLOURS = {"ok": "#2da44e", "running": "#2f81f7", "problem": "#e5342b", "idle": "#8b949e"}


def ago(t, now=None):
    now = now or time.time()
    day = time.strftime("%Y%j", time.localtime(t))
    for back, word in ((0, "today"), (86400, "yesterday")):
        if day == time.strftime("%Y%j", time.localtime(now - back)):
            return word + time.strftime(" at %H:%M", time.localtime(t))
    return time.strftime("%d %b %Y", time.localtime(t))


def describe(setup, s):
    """(which colour, what to say) from the service's answers, or None, None if it gives none."""
    if s is None:
        return "idle", "The BackUpHub service is not running"
    if setup:
        return "idle", "Not set up yet. Choose Open"
    if s["running"]:
        return "running", "Backing up now"
    if s["problems"]:
        return "problem", "1 problem needs a look" if s["problems"] == 1 else f"{s['problems']} problems need a look"
    return ("ok", "Backups are fine") if s["last"] else ("idle", "No backups yet")


def drawing(state):
    from PIL import Image, ImageDraw
    place = os.path.join(sys._MEIPASS if FROZEN else os.path.join(os.path.dirname(here), "app", "static"), "icon-192.png")
    image = Image.open(place).convert("RGBA").resize((64, 64))
    ImageDraw.Draw(image).ellipse((36, 36, 63, 63), fill=COLOURS[state], outline="white", width=3)
    return image


class Tray:
    def __init__(self):
        import pystray
        self.state, self.text, self.s, self.window, self.misses, self.problems, self.closing = "idle", "Starting...", None, None, 0, 0, threading.Event()
        item, menu = pystray.MenuItem, pystray.Menu
        self.icon = pystray.Icon("BackUpHub", drawing("idle"), "BackUpHub", menu(
            item(lambda _: self.text, None, enabled=False),
            item(lambda _: "Last good backup: " + (ago(self.s["last"]) if self.s and self.s["last"] else "none"), None, enabled=False),
            menu.SEPARATOR,
            item("Open BackUpHub", lambda: self.open(), default=True),
            item("Back up now", lambda: self.run(), enabled=lambda _: bool(self.s and self.s["jobs"] and not self.s["running"])),
            menu.SEPARATOR,
            item("Hide this icon (backups continue)", lambda: self.close())))

    def open(self, code=""):
        if not tell("window", "show " + code):
            # Not as an argument, which other users of the computer could see.
            self.window = subprocess.Popen(command("--window"), env={**os.environ, "HUB_CODE": code})

    def run(self):
        try:
            ask("/api/tray/run", post=True)
            self.say("The backup starts in a few seconds.")
        except (OSError, ValueError):
            self.say("The backup could not be started. Open BackUpHub to see why.")

    def say(self, text):
        try:
            self.icon.notify(text, "BackUpHub")
        except Exception as e:
            print(f"Could not show a message: {e!r}", flush=True)

    def close(self):
        self.closing.set()
        self.icon.stop()

    def look(self):
        try:
            setup = ask("/api/state")["setup_needed"]
            self.s, self.misses = ask("/api/tray"), 0
        except (OSError, ValueError, KeyError):
            self.misses += 1
            if self.misses < 3:  # an update takes a moment
                return
            setup, self.s = False, None
        state, self.text = describe(setup, self.s)
        if state != self.state:
            self.state = state
            self.icon.icon = drawing(state)
        self.icon.title = "BackUpHub: " + self.text
        self.icon.update_menu()
        if self.s:
            if self.s["problems"] > self.problems:
                self.say(self.text + ". Open BackUpHub to see what is wrong.")
            self.problems = self.s["problems"]

    def watch(self, icon):
        icon.visible = True
        while not self.closing.is_set():
            try:
                self.look()
            except Exception as e:
                print(f"Status problem: {e!r}", flush=True)
            self.closing.wait(10)

    def start(self):
        if not WINDOWS:
            self.reopen()
        self.icon.run(self.watch)

    def reopen(self):
        """A click on the app while it runs already comes here on a Mac, and does not start it again."""
        import AppKit
        tray = self

        class Delegate(AppKit.NSObject):
            def applicationShouldHandleReopen_hasVisibleWindows_(self, app, visible):
                tray.open()
                return False
        self.delegate = Delegate.alloc().init()
        AppKit.NSApplication.sharedApplication().setDelegate_(self.delegate)


def setup_code():
    """On a Mac the installer leaves it here for the user, as others could read it in a command."""
    path = os.path.join(folder(), "setup-code")
    try:
        with open(path) as f:
            code = f.read().strip()
        os.remove(path)
        return code
    except OSError:
        return ""


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--tray", action="store_true")
    p.add_argument("--window", action="store_true")
    p.add_argument("--code", default="")
    a, _ = p.parse_known_args()  # a Mac can add its own
    if sys.stdout is None or FROZEN:  # no console to write to
        sys.stdout = sys.stderr = open(os.path.join(folder(), "window.txt" if a.window else "tray.txt"), "w", buffering=1, encoding="utf-8")
    code = a.code or (os.environ.pop("HUB_CODE", "") if a.window else setup_code())
    if a.window:
        return show_window(code)
    if tell("tray", "hello" if a.tray else "open " + code):
        return
    tray = Tray()
    listen("tray", lambda text: text.startswith("open") and tray.open(text.removeprefix("open").strip()))
    if not a.tray:
        tray.open(code)
    tray.start()


if __name__ == "__main__":
    main()
