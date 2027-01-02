"""Makes one small picture, in a process of its own. Backed-up pictures can come from anyone, and the programs that read
pictures have had security holes, so this runs without rights and with little memory. Usage: thumb.py SIDE RAW < file > jpeg"""
import io
import os
import sys

try:
    import resource
except ImportError:  # Windows
    resource = None


def main():
    side, raw = int(sys.argv[1]), sys.argv[2] == "raw"
    from PIL import Image, ImageOps
    try:
        import pillow_heif
        pillow_heif.register_heif_opener()
    except ImportError:
        pass
    Image.preinit()
    Image.MAX_IMAGE_PIXELS = 150_000_000
    data = sys.stdin.buffer.read()
    for what, most in (("RLIMIT_AS", 1 << 30), ("RLIMIT_CPU", 20), ("RLIMIT_NOFILE", 16), ("RLIMIT_FSIZE", 0)) if resource else ():
        try:
            resource.setrlimit(getattr(resource, what), (most, most))
        except (OSError, ValueError):
            if sys.platform != "darwin":  # a Mac does not limit memory this way
                raise
    if hasattr(os, "getuid") and os.getuid() == 0:
        try:
            os.setgroups([])
            os.setgid(65534)
            os.setuid(65534)
        except OSError:
            pass  # in a container that may not do this
    picture = None
    if raw:
        # Cameras put finished JPEG pictures inside their raw files. Take the smallest that is big enough.
        at, found = data.find(b"\xff\xd8\xff"), []
        for _ in range(12):
            if at < 0:
                break
            try:
                found.append(Image.open(io.BytesIO(data[at:]), formats=["JPEG"]))
            except Exception:
                pass
            at = data.find(b"\xff\xd8\xff", at + 3)
        size = lambda p: max(p.size)
        enough = [p for p in found if size(p) >= side]
        picture = min(enough, key=size) if enough else max(found, key=size, default=None)
    else:
        picture = Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF", "HEIF"])
    if picture is None:
        raise SystemExit("no picture inside")
    if picture.format == "JPEG":
        picture.draft("RGB", (side, side))  # much quicker for big ones
    picture = ImageOps.exif_transpose(picture)
    picture.thumbnail((side, side))
    picture.convert("RGB").save(sys.stdout.buffer, "JPEG", quality=80)


main()
