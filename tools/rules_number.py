"""Prints the "rulesNumber" of a mod: one number for the files that make its rules, the same one the game and the launcher work out
(DMB's lib/modding/ModFiles.cpp, rulesNumber). Two copies of a mod with one version number and different rules have different numbers.

Every .json under Content/config, unpacked or in Content.zip, of the mod and of its parts (the folders under "mods") is a line
"<its path in lower case> <its CRC-32 as 8 hex digits>\\n". Paths with "translation" in them are left out. The lines are sorted, and the
number is the CRC-32 of all of them together. Pictures, sounds, texts and mod.json do not count. It is never 0.

    python tools/rules_number.py MODFOLDER_OR_MOD.zip ...
    python tools/rules_number.py --selftest
"""
import io
import os
import sys
import tempfile
import zipfile
import zlib


def lower(name):
    """ASCII letters only, as the game does it."""
    return "".join(chr(ord(c) + 32) if "A" <= c <= "Z" else c for c in name)


def packed_name(info):
    """A name in a zip as the game reads it: its bytes."""
    name = info.orig_filename.replace("\\", "/")
    return name.encode("utf-8" if info.flag_bits & 0x800 else "cp437").decode("latin-1")


def number(files):
    """files: (path below the mod's folder with "/" separators, bytes or None, CRC-32 or None) of every file of the mod."""
    lines = []

    def add(path, crc):
        if path.endswith(".json") and "translation" not in path:
            lines.append(("%s %08x\n" % (path, crc)).encode("latin-1"))

    for path, read, crc in files:
        path = lower(path)
        parts = path.split("/")
        at = 0
        while len(parts) > at + 2 and parts[at] == "mods":
            at += 2
        rest = parts[at:]
        if rest == ["content.zip"]:
            with zipfile.ZipFile(io.BytesIO(read())) as inner:
                for info in inner.infolist():
                    name = lower(packed_name(info))
                    if name.startswith("config/"):
                        add("/".join(parts[:-1] + ["content", name]), info.CRC)
        elif rest[:2] == ["content", "config"] and path.endswith(".json"):
            add(path, zlib.crc32(read()) if crc is None else crc)
    value = zlib.crc32(b"".join(sorted(lines)))
    return value or 1


def of_folder(folder):
    found = []
    for directory, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(directory, name)
            found.append((os.path.relpath(path, folder).replace(os.sep, "/").encode("utf-8").decode("latin-1"),
                          lambda p=path: open(p, "rb").read(), None))
    return number(found)


def of_zip(archive):
    """The mod in an archive, below the folder of its first mod.json, as the launcher unpacks it."""
    with zipfile.ZipFile(archive) as z:
        names = [i for i in z.infolist() if not i.is_dir()]
        tops = [i.filename.replace("\\", "/")[:-len("mod.json")] for i in names if i.filename.lower().endswith("mod.json")]
        if not tops:
            raise ValueError("no mod.json in the archive")
        top = min(tops, key=lambda t: (t.count("/"), t))
        return number([(packed_name(i)[len(top):], lambda i=i: z.read(i), i.CRC) for i in names if packed_name(i).startswith(top)])


def selftest():
    config = b'{ "a" : 1 }'
    with tempfile.TemporaryDirectory() as tmp:
        def put(path, data):
            path = os.path.join(tmp, path)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(data)

        def packed(files):
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
                for name, data in files.items():
                    z.writestr(name, data)
            return out.getvalue()
        put("one/mod.json", b"{}")
        put("one/Content/Config/A.json", config)
        put("one/content/config/translation/german.json", b"{}")
        put("one/Mods/Part/Content.zip", packed({"config/b.JSON": config, "Sprites/x.json": b"1"}))
        put("two/mod.json", b'{ "other" : 1 }')
        put("two/Content.zip", packed({"Config/a.json": config, "data/pic.png": b"x"}))
        put("two/mods/part/content/config/b.json", config)
        put("three/mod.json", b"{}")
        put("three/content/config/a.json", config + b" ")
        put("three/mods/part/content/config/b.json", config)
        put("four/mod.json", b"{}")
        one, two, three, four = (of_folder(os.path.join(tmp, name)) for name in ("one", "two", "three", "four"))
        assert one == two != three, (one, two, three)
        assert four == 1, four
        crc = "%08x" % zlib.crc32(config)
        assert one == zlib.crc32(("content/config/a.json %s\nmods/part/content/config/b.json %s\n" % (crc, crc)).encode())
        put("whole.zip", packed({"mod-abc/mod.json": b"{}", "mod-abc/Content/config/a.json": config, "mod-abc/mods/part/content/config/b.json": config}))
        assert of_zip(os.path.join(tmp, "whole.zip")) == one
    print("rules_number selftest: 5 checks pass")
    return 0


def main(argv):
    if argv == ["--selftest"]:
        return selftest()
    if not argv:
        print(__doc__)
        return 2
    for path in argv:
        print("%08x  %s" % (of_folder(path) if os.path.isdir(path) else of_zip(path), path))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
