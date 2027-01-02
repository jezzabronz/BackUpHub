"""The real window on Windows or a Mac, against a client that runs already. tests/native_check.py starts this.
Needs HUB_PORT, HUB_CERT, HUB_DESKTOP (a folder for its own things), PASSWORD, LINK (to a file) and EXPECT (what is in it).
With WRONG=1, HUB_CERT is another certificate, and the page must not open."""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "native"))
import desktop

result, target = [], os.path.join(desktop.folder(), "download here é.txt")
threading.Timer(100, lambda: (print("The window took too long", result, flush=True), os._exit(3))).start()


def until(window, script, what):
    for _ in range(150):
        try:
            if value := window.run_js(script):
                return value
        except Exception as e:
            print("script:", repr(e))
        time.sleep(0.2)
    raise AssertionError(f"waited for {what}, have: {window.run_js('document.body.innerText.slice(0, 600)')}")


def wrong(window):
    time.sleep(10)
    assert not window.run_js("document.getElementById('main') ? 1 : 0"), "a page with the wrong certificate was opened"


def right(window):
    until(window, "document.querySelector('input[type=password]') ? 1 : 0", "the sign-in page")
    assert window.run_js("DESKTOP ? 1 : 0"), "the page does not know that it is in the app"
    window.run_js(f"document.querySelector('input[type=password]').value = {os.environ['PASSWORD']!r}; [...document.querySelectorAll('button')].find(b => b.textContent === 'Sign in').click()")
    until(window, "document.querySelector('.tabs') ? 1 : 0", "the tabs after signing in")
    window.run_js(f"const a = document.createElement('a'); a.href = {os.environ['LINK']!r}; a.textContent = 'x'; document.body.append(a); a.click()")
    for _ in range(150):
        if os.path.exists(target) and os.path.getsize(target):
            break
        time.sleep(0.2)
    print("folder:", os.listdir(desktop.folder()), window.run_js("location.href + ' ' + document.body.innerText.slice(0, 200)"), flush=True)
    with open(target, encoding="utf-8") as f:
        assert f.read() == os.environ["EXPECT"]
    until(window, "document.querySelector('.tabs') ? 1 : 0", "the page after a download")
    assert desktop.tell("window", "show"), "a second start cannot find this window"


def ready(window):
    try:
        (wrong if os.environ.get("WRONG") else right)(window)
        result.append("ok")
    except BaseException as e:
        result.append(repr(e))
    finally:
        window.destroy()


if os.environ.get("WRONG"):
    desktop.ask = lambda *_, **__: {}  # so that only the window itself can notice
if desktop.WINDOWS:
    from webview.platforms import edgechromium as edge
    forms = edge.WinForms

    class Dialog:
        def ShowDialog(self, _):
            self.FileName = target
            return forms.DialogResult.OK

    class Forms:
        SaveFileDialog = Dialog

        def __getattr__(self, name):
            return getattr(forms, name)
    edge.WinForms = Forms()
else:
    desktop.save_as = lambda name: target
    desktop.say = lambda text: result.append("said: " + text)
    import faulthandler; faulthandler.enable()
desktop.show_window(ready=ready)
print("WINDOW", result, flush=True)
os._exit(0 if result == ["ok"] else 1)
