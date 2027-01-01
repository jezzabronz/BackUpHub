"""Which backed-up files a browser can show, and how to show them safely.

The files could hold anything, and they are sent from the same address as BackUpHub itself. So nothing in them
may run: web pages and SVG drawings are shut in a sandbox without scripts, and everything else is sent as plain text.
"""
import codecs
import os

MEDIA = {
    "png": "image/png", "apng": "image/apng", "jpg": "image/jpeg", "jpeg": "image/jpeg", "jfif": "image/jpeg", "gif": "image/gif",
    "webp": "image/webp", "avif": "image/avif", "bmp": "image/bmp", "ico": "image/x-icon", "pdf": "application/pdf",
    "mp4": "video/mp4", "m4v": "video/mp4", "webm": "video/webm", "ogv": "video/ogg", "mov": "video/mp4",
    "mp3": "audio/mpeg", "m4a": "audio/mp4", "aac": "audio/aac", "ogg": "audio/ogg", "oga": "audio/ogg", "opus": "audio/ogg",
    "wav": "audio/wav", "flac": "audio/flac",
}
PAGES = {"html": "text/html", "htm": "text/html", "svg": "image/svg+xml"}
TEXT = set("""txt text log md markdown rst csv tsv json jsonl json5 geojson xml yaml yml toml ini cfg conf config properties env service timer
    sh bash zsh fish ps1 bat cmd py pyi js mjs cjs ts tsx jsx css scss sass less vue svelte php rb pl lua go rs java kt kts swift c h cc cpp hpp cs
    r sql graphql proto gradle cmake make mk dockerfile tf hcl nix diff patch tex bib srt vtt sub ics vcf eml rules list lock gitignore
    dockerignore editorconfig bak old orig""".split())
INSIDE = "default-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'"
SANDBOX = "sandbox; frame-ancestors 'self'; default-src 'none'; img-src data:; media-src data:; font-src data:; style-src 'unsafe-inline'"


def kind(name):
    """media, page or text if it is worth offering to open this file, or None."""
    ext = os.path.splitext(name.lstrip("."))[1][1:].lower()
    if ext in MEDIA:
        return "media"
    if ext in PAGES:
        return "page"
    # Files such as README, Dockerfile and .bashrc are nearly always text. looks_like_text() has the last word.
    return "text" if ext in TEXT or not ext else None


def headers(name):
    """(content type, extra headers)"""
    k, ext = kind(name), os.path.splitext(name.lstrip("."))[1][1:].lower()
    if k == "media":
        # The page shows a PDF inside itself, which is otherwise not allowed. The browser's PDF viewer does not work in a sandbox.
        return MEDIA[ext], {"Content-Security-Policy": INSIDE} if ext == "pdf" else {}
    return (PAGES[ext] if k == "page" else "text/plain; charset=utf-8"), {"Content-Security-Policy": SANDBOX}


def looks_like_text(start):
    if b"\0" in start:
        return False
    try:
        codecs.getincrementaldecoder("utf-8")().decode(start)  # allows a character cut off at the end
        return True
    except UnicodeDecodeError:
        # Older text files use other encodings. They still have almost no control characters.
        return sum(c < 32 and c not in b"\t\n\r\f\x1b" for c in start) * 100 < len(start)
