"""The automatic checks before a version of a mod is offered to players (PROCEDURE "vet every upstream mod change", step 3). Used by
hold_mod.py; by itself it checks an archive and changes nothing.

    python tools/vet_mod.py MOD_ID MOD.zip [--engine 1.7.5]
    python tools/vet_mod.py --selftest

It looks at: the archive opens and has one mod in it; its mod.json reads; the VCMI versions it asks for, against the one DMB runs on; every
mod it depends on is in the list; no "ai" or "generator" folder (code runs only from DMB's own entries); against the version held so far:
the license line is the same and the size differs by less than a quarter. The load test and the join test stay a person's work.
"""
import argparse
import json
import os
import re
import sys
import tempfile
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from addon_hash import zip_pins

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILT_IN = {"vcmi", "core"}


def lenient(text):
    """VCMI's JSON: // and /* */ comments and commas before a closing bracket are allowed."""
    out, i, quoted = [], 0, False
    while i < len(text):
        c = text[i]
        if quoted:
            out.append(c)
            if c == "\\" and i + 1 < len(text):
                i += 1
                out.append(text[i])
            elif c == '"':
                quoted = False
        elif c == '"':
            quoted = True
            out.append(c)
        elif text.startswith("//", i):
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = len(text) if end < 0 else end + 2
            continue
        else:
            out.append(c)
        i += 1
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", "".join(out)), strict=False)


def modjson_in(archive):
    """(path in the archive, its values) of the mod's own mod.json: the one nearest to the top."""
    with zipfile.ZipFile(archive) as z:
        bad = z.testzip()
        if bad:
            raise ValueError("a file in the archive is damaged: %s" % bad)
        found = [n for n in z.namelist() if n.replace("\\", "/").lower().rsplit("/", 1)[-1] == "mod.json"]
        if not found:
            raise ValueError("no mod.json in the archive")
        path = min(found, key=lambda n: (n.count("/"), n))
        return path, lenient(z.read(path).decode("utf-8-sig"))


def problems_of(mod_id, archive, engine, known, before=None):
    """What speaks against offering this archive, as sentences. known: the ids in the list; before: the held entry it would replace."""
    from build_catalog import version_tuple
    try:
        _, values = modjson_in(archive)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        return ["the archive cannot be used: %s" % exc]
    found = []
    if not str(values.get("version", "")).strip():
        found.append("mod.json names no version")
    asks = values.get("compatibility") or {}
    low, high = version_tuple(asks.get("min")), version_tuple(asks.get("max"))
    if low and tuple(engine[:len(low)]) < low:
        found.append("it needs VCMI %s, DMB runs on %s" % (asks["min"], ".".join(map(str, engine))))
    if high and tuple(engine[:len(high)]) > high:
        found.append("it runs up to VCMI %s, DMB runs on %s" % (asks["max"], ".".join(map(str, engine))))
    for needed in values.get("depends") or []:
        if needed.lower().split(".")[0] not in known | BUILT_IN | {mod_id}:
            found.append("it depends on %s, which is not in the list" % needed)
    code = sorted(zip_pins(archive))
    if code:
        found.append("it brings code: %s" % ", ".join(code))
    if before:
        if before.get("license", "") != values.get("licenseName", ""):
            found.append("the license line changed from \"%s\" to \"%s\"" % (before.get("license", ""), values.get("licenseName", "")))
        size = os.path.getsize(archive) / 1048576
        if before.get("downloadSize") and abs(size - before["downloadSize"]) > before["downloadSize"] / 4:
            found.append("the size changed from %.2f to %.2f MB" % (before["downloadSize"], size))
    return found


def selftest():
    with tempfile.TemporaryDirectory() as tmp:
        def made(name, files):
            path = os.path.join(tmp, name)
            with zipfile.ZipFile(path, "w") as z:
                for n, data in files.items():
                    z.writestr(n, data)
            return path
        good = '{ // a comment\n "version" : "1.2", "licenseName" : "X", "compatibility" : { "min" : "1.7.0", }, "depends" : [ "hota", ], }'
        engine, known = (1, 7, 5), {"hota"}
        a = made("a.zip", {"m-1/m/mod.json": good, "m-1/m/mods/p/mod.json": "{}"})
        assert modjson_in(a)[0] == "m-1/m/mod.json"
        assert problems_of("m", a, engine, known) == []
        assert problems_of("m", a, engine, set()) == ["it depends on hota, which is not in the list"]
        assert problems_of("m", made("b.zip", {"m/mod.json": good.replace("1.7.0", "1.8.0")}), engine, known) == ["it needs VCMI 1.8.0, DMB runs on 1.7.5"]
        assert problems_of("m", made("c.zip", {"m/mod.json": good, "m/ai/x.dll": "1"}), engine, known) == ["it brings code: m/ai"]
        assert "no mod.json" in problems_of("m", made("d.zip", {"x": "1"}), engine, known)[0]
        assert problems_of("m", a, engine, known, {"license": "Y"}) == ['the license line changed from "Y" to "X"']
        assert "size changed" in problems_of("m", a, engine, known, {"license": "X", "downloadSize": 5})[0]
        with open(os.path.join(tmp, "e.zip"), "wb") as fh:
            fh.write(b"not a zip")
        assert "cannot be used" in problems_of("m", os.path.join(tmp, "e.zip"), engine, known)[0]
    print("vet_mod selftest: 9 checks pass")
    return 0


def main(argv):
    if argv == ["--selftest"]:
        return selftest()
    from build_catalog import version_tuple, ENGINE_FALLBACK
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("mod")
    ap.add_argument("archive")
    ap.add_argument("--engine", default=".".join(map(str, ENGINE_FALLBACK)))
    args = ap.parse_args(argv)
    known = {k.lower() for k in json.load(open(os.path.join(ROOT, "dmb-1.7.json"), encoding="utf-8"))["availableMods"]}
    held = os.path.join(ROOT, "held", args.mod + ".json")
    before = json.load(open(held, encoding="utf-8")) if os.path.exists(held) else None
    found = problems_of(args.mod, args.archive, version_tuple(args.engine), known, before)
    print("\n".join("- " + p for p in found) if found else "%s: nothing speaks against it" % args.mod)
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
