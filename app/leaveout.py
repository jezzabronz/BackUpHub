"""Which files the "Leave out" patterns of a job match. The same rules as rsync, which makes the backups in normal folders."""
import re


def _translate(p):
    out, i = "", 0
    while i < len(p):
        c = p[i]
        if c == "*":
            deep = p.startswith("**", i)
            out += ".*" if deep else "[^/]*"
            i += 2 if deep else 1
            continue
        if c == "[" and (end := p.find("]", i + 2)) > 0:
            inner = p[i + 1:end].replace("\\", "\\\\")
            out += "[" + ("^" + inner[1:] if inner[0] in "!^" else inner) + "]"
            i = end
        elif c == "?":
            out += "[^/]"
        elif c == "\\" and i + 1 < len(p) and re.search(r"[*?\[]", p):  # rsync's rule for when a backslash is special
            i += 1
            out += re.escape(p[i])
        else:
            out += re.escape(c)
        i += 1
    return out


def check(patterns):
    """Tidies the patterns. Raises ValueError for one that cannot be used to delete things."""
    out = [p.strip() for p in patterns if p.strip()]
    if not out:
        raise ValueError("Add at least one pattern")
    for p in out:
        if any(c in p for c in "\r\n\0"):
            raise ValueError("A pattern cannot have a line break in it")
        if not p.strip("/*?. "):
            raise ValueError(f"{p} would match everything")
    return out


def matcher(patterns):
    """A function of (path, whether it is a folder). A matched folder goes with everything in it."""
    names, paths = [], []
    for p in patterns:
        only_folders, body = p.endswith("/"), p.rstrip("/")
        if body.endswith("/***"):
            body = body[:-4]
        whole = "/" in body or "**" in body
        text = ("" if body.startswith("/") else "(?:.*/)?" if whole else "") + _translate(body)
        (paths if whole else names).append((re.compile(text, re.S), only_folders))

    def match(path, folder):
        name = path.rsplit("/", 1)[-1]
        return any((folder or not f) and r.fullmatch(name) for r, f in names) or any((folder or not f) and r.fullmatch(path) for r, f in paths)
    return match
