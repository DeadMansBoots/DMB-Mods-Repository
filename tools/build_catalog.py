"""Builds Dead Man's Boots' two mod lists: VCMI's official mod index merged with DMB's accepted entries (entries/<mod-id>.json). When an id is in
both, DMB's entry wins. dmb-1.7.json is what beta 19.15 and older read; dmb-1.8.json is what the game on VCMI 1.8.0 reads, with its own tested
versions (held-1.8/) and its own entries where a mod differs (entries-1.8/).
The catalog holds pointers only: every mod stays its own project, with its mod.json and its download
wherever its author publishes them.

    python tools/build_catalog.py [--vcmi-index URL_OR_FILE] [--check] [--gate-report FILE] [--selftest]

--check validates the entries and the merge without writing (the pull-request check). Otherwise
A list is written when its content changed. If a VCMI index cannot be read, that list is not written
and the exit code is 1, so its last good version stays in place.

The engine gate: every mod's newest mod.json (the address in its entry) is compared with the engine
version the list is for (LISTS; fixed numbers, because players of the old list stay on the old engine). A mod that needs a newer engine than DMB has
(its "compatibility" min above it, or its max below it) is not offered: the catalog keeps the
mod's previous entry when that one is still compatible, and leaves the mod out when it is not. The
mods this happened to are written to the --gate-report file, and the workflow opens an issue for each.
A mod whose mod.json cannot be read is left as it is (nothing is known about it).

Held versions: a mod with a file in held/ (tools/hold_mod.py writes it) is offered at the version that was tested, by an address with the
commit in it, whatever its authors publish meanwhile. The entry gets "rulesNumber" (tools/rules_number.py), by which the launcher sees an
installed copy with other files under the same version number. A newer commit in the authors' branch goes into the --gate-report file.
"""
import argparse
import json
import os
import re
import sys
import tempfile
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VCMI_INDEX = "https://raw.githubusercontent.com/vcmi/vcmi-mods-repository/develop/vcmi-1.7.json"
# the engine of the players who read dmb-1.7.json; hold_mod.py and vet_mod.py test mods against it
ENGINE_FALLBACK = (1, 7, 5)
VCMI_RELEASES = "https://api.github.com/repos/vcmi/vcmi/releases?per_page=30"
OUT = os.path.join(ROOT, "dmb-1.7.json")
# "own_pins": whether entries marked "pinned" (DMB's copy of a mod the old engine cannot run) belong to the list
LISTS = [
    {"out": OUT, "index": VCMI_INDEX, "engine": ENGINE_FALLBACK, "held": "held", "entries": ("entries",), "own_pins": True},
    {"out": os.path.join(ROOT, "dmb-1.8.json"), "index": VCMI_INDEX.replace("vcmi-1.7", "vcmi-1.8"), "engine": (1, 8, 0), "held": "held-1.8",
     "entries": ("entries", "entries-1.8"), "own_pins": False},
]
# a held version that is an author's release file: the address of its mod.json has the commit, the file is checked by its SHA-256
RELEASE_KEYS = {"mod": str, "download": str, "downloadSize": (int, float), "sha256": str}
REQUIRED = {"mod": str, "download": str, "downloadSize": (int, float)}
# "pinned": why this entry points at DMB's own copy of a mod (a mod DMB keeps at a version its engine can run); such an entry is not marked as DMB's own mod
OPTIONAL = {"screenshots": list, "descriptionURL": str, "githubStars": int, "codeSha256": (str, list), "pinned": str}
# A mod that brings code (an AI plugin's "ai" folder, a map generator's "generator" folder) runs in DMB
# only when its entry here pins that folder: DMB's release\addon_hash.py prints the pin. Only DMB's own
# entries may pin; a pin arriving from VCMI's index is dropped.
PIN = re.compile(r"[0-9a-f]{64}")


MAX_DOWNLOAD = 512 * 1024 * 1024


def pin_problem(value):
    pins = value if isinstance(value, list) else [value]
    if not pins or not all(isinstance(p, str) and PIN.fullmatch(p) for p in pins):
        return "codeSha256 must be 64 lower-case hex digits, or a list of them"
    return None


def verify_pins(entries, strict):
    """Fetches each pinned entry's download and hashes it as the game will: every code folder in it
    must be one of the entry's pins. A download that cannot be fetched fails only a strict (pull
    request) check; a pin that does not match always fails."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from addon_hash import zip_pins
    problems = []
    for mod_id, entry in sorted(entries.items()):
        if "codeSha256" not in entry:
            continue
        pins = entry["codeSha256"] if isinstance(entry["codeSha256"], list) else [entry["codeSha256"]]
        try:
            with tempfile.TemporaryDirectory() as tmp:
                archive = os.path.join(tmp, "mod.zip")
                size = 0
                with urllib.request.urlopen(entry["download"], timeout=300) as r, open(archive, "wb") as fh:
                    for chunk in iter(lambda: r.read(1 << 20), b""):
                        size += len(chunk)
                        if size > MAX_DOWNLOAD:
                            raise ValueError("larger than %d MB" % (MAX_DOWNLOAD >> 20))
                        fh.write(chunk)
                found = zip_pins(archive)
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            message = "%s: its download could not be checked (%s)" % (mod_id, exc)
            if strict:
                problems.append(message)
            else:
                print("warning: " + message)
            continue
        if not found:
            problems.append("%s: codeSha256 is given, but its download has no ai or generator folder beside a mod.json" % mod_id)
        for folder, (value, count) in found.items():
            if value in pins:
                print("%s: %s pinned (%d files, %s)" % (mod_id, folder, count, value))
            else:
                problems.append("%s: %s in the download hashes to %s, which codeSha256 does not list" % (mod_id, folder, value))
    return problems


def load_vcmi(source):
    if re.match(r"https?://", source):
        with urllib.request.urlopen(source, timeout=60) as r:
            doc = json.loads(r.read())
    else:
        with open(source, encoding="utf-8") as fh:
            doc = json.load(fh)
    mods = doc.get("availableMods") if isinstance(doc, dict) else None
    if not isinstance(mods, dict) or not mods:
        raise ValueError("VCMI's index has no availableMods")
    return mods


HELD_KEYS = {"mod": str, "download": str, "downloadSize": (int, float), "rulesNumber": str, "version": str, "license": str, "repository": str, "branch": str, "commit": str, "vetted": str, "by": str}


def load_held(folder=None):
    """The versions DMB holds, one file per mod: ({id: held entry}, [problems])."""
    folder = folder or os.path.join(ROOT, "held")
    held, problems = {}, []
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                entry = json.load(fh)
        except ValueError as exc:
            problems.append("held/%s: not JSON (%s)" % (name, exc))
            continue
        if set(entry) == set(RELEASE_KEYS):
            if all(isinstance(entry[key], kind) for key, kind in RELEASE_KEYS.items()) and PIN.fullmatch(entry["sha256"]) and re.search(r"/[0-9a-f]{40}/", entry["mod"]) \
                    and entry["mod"].startswith("https://") and entry["download"].startswith("https://"):
                held[name[:-5]] = entry
            else:
                problems.append("held/%s: a release file needs https addresses, a commit in mod.json's and a SHA-256" % name)
            continue
        wrong = [key for key, kind in HELD_KEYS.items() if not isinstance(entry.get(key), kind)]
        wrong += [key for key in entry if key not in HELD_KEYS and key != "despite"]
        if not wrong:
            commit = entry["commit"]
            if not re.fullmatch(r"[0-9a-f]{40}", commit) or entry["download"] != "https://github.com/%s/archive/%s.zip" % (entry["repository"], commit) \
                    or not entry["mod"].startswith("https://raw.githubusercontent.com/%s/%s/" % (entry["repository"], commit)):
                wrong.append("commit (every address must have it)")
            if not re.fullmatch(r"[0-9a-f]{8}", entry["rulesNumber"]):
                wrong.append("rulesNumber")
        if wrong:
            problems.append("held/%s: %s missing, unknown or not right" % (name, ", ".join(wrong)))
        else:
            held[name[:-5]] = entry
    return held, problems


FIXED = re.compile(r"https://github\.com/[^/]+/[^/]+/archive/[0-9a-f]{40}\.zip")


def number_problems(entries, own=False):
    """"rulesNumber" and an address with a fixed commit go together. Behind an address whose files can change, the launcher would offer the same "Update" for
    ever; own: DMB's own files, where a fixed commit without the number is an oversight too."""
    found = []
    for mod_id, entry in sorted(entries.items()):
        if not isinstance(entry, dict):
            continue
        fixed = isinstance(entry.get("download"), str) and FIXED.fullmatch(entry["download"])
        if "rulesNumber" in entry and not fixed:
            found.append("%s: rulesNumber is given, but the download has no fixed commit in its address (%s)" % (mod_id, entry.get("download")))
        if own and fixed and "rulesNumber" not in entry:
            found.append("%s: the download has a fixed commit in its address, but rulesNumber is missing (tools/hold_mod.py writes both)" % mod_id)
    return found


def offer_held(merged, held):
    """The list with each held mod at its held version; pictures, description and stars stay those of the list's entry. A mod no list has is not offered."""
    result = dict(merged)
    for mod_id, entry in held.items():
        if mod_id in result:
            listed = result[mod_id] if isinstance(result[mod_id], dict) else {}  # VCMI's 1.8 index has plain addresses of mod.json too
            result[mod_id] = dict(listed, **{key: entry[key] for key in ("mod", "download", "downloadSize", "rulesNumber", "sha256") if key in entry})
    return result


def moved_on(held, fetch):
    """The held mods whose authors' branch has another commit by now, as report items; one that cannot be asked about is left for the next run."""
    def newest(entry):
        try:
            return json.loads(fetch("https://api.github.com/repos/%s/commits/%s" % (entry["repository"], entry["branch"])) or "{}").get("sha")
        except ValueError:
            return None
    ids = sorted(i for i in held if "branch" in held[i])  # a held release file has no branch to watch
    with ThreadPoolExecutor(max_workers=6) as pool:
        found = dict(zip(ids, pool.map(lambda i: newest(held[i]), ids)))
    return [{"kind": "moved", "mod": i, "version": held[i]["version"], "repository": held[i]["repository"], "branch": held[i]["branch"], "held": held[i]["commit"], "newest": found[i]}
            for i in ids if found[i] and found[i] != held[i]["commit"]]


def load_entries(folder="entries"):
    """DMB's entries: one file per mod, named for the mod's id (lower case, as the launcher keys them)."""
    folder = os.path.join(ROOT, folder)
    entries, problems = {}, []
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if not name.endswith(".json"):
            continue
        mod_id = name[:-5]
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", mod_id):
            problems.append("%s: the file name must be the mod's id, lower case" % name)
            continue
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as fh:
                entry = json.load(fh)
        except ValueError as exc:
            problems.append("%s: not JSON (%s)" % (name, exc))
            continue
        for key, kind in REQUIRED.items():
            if not isinstance(entry.get(key), kind):
                problems.append("%s: %s is missing or not a %s" % (name, key, getattr(kind, "__name__", "number")))
        for key in entry:
            if key not in REQUIRED and key not in OPTIONAL:
                problems.append("%s: unknown key %s" % (name, key))
        for key in ("mod", "download"):
            if isinstance(entry.get(key), str) and not entry[key].startswith("https://"):
                problems.append("%s: %s must be an https address" % (name, key))
        if "codeSha256" in entry and pin_problem(entry["codeSha256"]):
            problems.append("%s: %s" % (name, pin_problem(entry["codeSha256"])))
        entries[mod_id] = entry
    return entries, problems


# ---------------------------------------------------------------------------------------------------
# the engine gate

def version_tuple(text):
    """'1.8.0' -> (1, 8, 0); '1.8' -> (1, 8); anything without a leading number -> None."""
    found = re.match(r"\s*(\d+)(?:\.(\d+))?(?:\.(\d+))?", text or "")
    if not found:
        return None
    return tuple(int(part) for part in found.groups() if part is not None)


def modjson_facts(text):
    """(version, min, max) from a mod.json's text. mod.json is VCMI's lenient JSON (comments, trailing commas), so it is read with patterns, not a JSON parser:
    the first "version" at the top (its own, before any submod) and the "compatibility" block with "min" and "max"."""
    version = re.search(r'"version"\s*:\s*"([^"]*)"', text)
    block = re.search(r'"compatibility"\s*:\s*\{([^}]*)\}', text)
    low = high = None
    if block:
        a = re.search(r'"min"\s*:\s*"([^"]*)"', block.group(1))
        b = re.search(r'"max"\s*:\s*"([^"]*)"', block.group(1))
        low = version_tuple(a.group(1)) if a else None
        high = version_tuple(b.group(1)) if b else None
    return (version.group(1) if version else "?"), low, high


def judge(entry, engine, fetch):
    """('ok'|'needs-newer'|'too-old'|'unknown', version, min, max) for one catalog entry, from the mod.json its address names."""
    address = entry if isinstance(entry, str) else entry.get("mod", "") if isinstance(entry, dict) else None
    text = fetch(address) if address else None
    if not text:
        return "unknown", "?", None, None
    version, low, high = modjson_facts(text)
    if low and tuple(engine[:len(low)]) < low:
        return "needs-newer", version, low, high
    if high and tuple(engine[:len(high)]) > high:
        return "too-old", version, low, high
    return "ok", version, low, high


def apply_gate(merged, previous, engine, fetch, workers=12):
    """Takes the merged list; returns (list, report). An entry that needs a newer engine is replaced by the previous list's entry for that mod when that one is compatible,
    otherwise left out. Entries with no readable mod.json stay."""
    ids = sorted(merged)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        verdicts = dict(zip(ids, pool.map(lambda i: judge(merged[i], engine, fetch), ids)))
    result, report = dict(merged), []
    for mod_id in ids:
        state, version, low, high = verdicts[mod_id]
        if state == "unknown":
            # nothing is known about this version this time (a failed fetch): when the previous list had the mod at another address, that one stays rather than a version that may be the held-back one
            before = previous.get(mod_id)
            if isinstance(before, dict) and isinstance(merged[mod_id], dict) and before.get("download") != merged[mod_id].get("download") and "dmbEntry" not in merged[mod_id] and "pinned" not in merged[mod_id] and "rulesNumber" not in merged[mod_id]:
                result[mod_id] = before
            continue
        if state == "ok":
            continue
        before = previous.get(mod_id)
        action = "left out of the list"
        if isinstance(before, dict) and isinstance(merged[mod_id], dict) and before.get("download") != merged[mod_id].get("download") and judge(before, engine, fetch)[0] == "ok":
            result[mod_id] = before
            action = "kept the previous entry"
        else:
            del result[mod_id]
        report.append({"mod": mod_id, "version": version, "needsMin": ".".join(map(str, low)) if low else "", "needsMax": ".".join(map(str, high)) if high else "",
                       "engine": ".".join(map(str, engine)), "state": state, "action": action})
    return result, report


def newer_vcmi_releases(engine, fetch):
    """VCMI releases (not drafts, not pre-releases) newer than the engine DMB runs on, as report items: moving DMB to a newer VCMI is a deliberate step, so each one opens an issue."""
    text = fetch(VCMI_RELEASES)
    try:
        releases = json.loads(text) if text else []
    except ValueError:
        releases = []
    found = []
    for release in releases if isinstance(releases, list) else []:
        if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
            continue
        tag = str(release.get("tag_name", ""))
        number = version_tuple(tag.lstrip("vV"))
        if number and number > tuple(engine[:len(number)]) and len(number) >= 2:
            found.append({"kind": "engine", "version": tag, "published": str(release.get("published_at", ""))[:10], "engine": ".".join(map(str, engine))})
    return found


def fetch_text(url, timeout=25):
    if not isinstance(url, str) or not url.startswith("https://"):
        return None
    try:
        headers = {"User-Agent": "dmb-catalog-gate"}
        if url.startswith("https://api.github.com/") and os.environ.get("GITHUB_TOKEN"):
            headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=timeout) as r:
            return r.read(2 * 1024 * 1024).decode("utf-8-sig", errors="replace")
    except (OSError, ValueError):
        return None


def selftest():
    docs = {
        "https://x/ok.json": '{ "version" : "1.2", "compatibility" : { "min" : "1.7.0" }, }',
        "https://x/new.json": '{ "version" : "2.0", "compatibility" : { "min" : "1.8.0" }, }',
        "https://x/nocompat.json": '{ "version" : "3" }',
        "https://x/old.json": '{ "version" : "4", "compatibility" : { "min" : "1.7.0", "max" : "1.6" } }',
        "https://x/maxok.json": '{ "version" : "5", "compatibility" : { "min" : "1.6.0", "max" : "1.7" } }',
        "https://x/pin.json": '{ "version" : "1.0.49", "compatibility" : { "min" : "1.7.0" } }',
        VCMI_RELEASES: json.dumps([{"tag_name": "1.8.0", "draft": False, "prerelease": False, "published_at": "2027-01-02T00:00:00Z"},
                                   {"tag_name": "1.9.0-rc1", "draft": False, "prerelease": True}, {"tag_name": "1.7.5", "draft": False, "prerelease": False},
                                   {"tag_name": "1.8.1", "draft": True, "prerelease": False}]),
    }
    fetch = docs.get
    engine = (1, 7, 5)
    assert version_tuple("1.8") == (1, 8) and version_tuple("junk") is None
    entry = lambda name, dl="d": {"mod": "https://x/%s.json" % name, "download": "https://x/%s.zip" % dl, "downloadSize": 1}
    merged = {"a-ok": entry("ok"), "b-new": entry("new", "newdl"), "c-none": entry("nocompat"), "d-old": entry("old"), "e-maxok": entry("maxok"), "f-gone": entry("missing"),
              "g-new-keep": entry("new", "newdl2"), "h-pinned": dict(entry("pin", "pindl"), pinned="kept")}
    previous = {"b-new": entry("new", "newdl"), "g-new-keep": entry("ok", "olddl")}
    result, report = apply_gate(merged, previous, engine, fetch)
    assert set(result) == {"a-ok", "c-none", "e-maxok", "f-gone", "g-new-keep", "h-pinned"}, sorted(result)
    assert result["g-new-keep"]["download"] == "https://x/olddl.zip"
    got = {r["mod"]: (r["state"], r["action"]) for r in report}
    assert got == {"b-new": ("needs-newer", "left out of the list"), "d-old": ("too-old", "left out of the list"), "g-new-keep": ("needs-newer", "kept the previous entry")}, got
    unreadable = {"i-down": {"mod": "https://x/unreachable.json", "download": "https://x/newdl.zip", "downloadSize": 1}}
    kept, _ = apply_gate(unreadable, {"i-down": entry("ok", "olddl")}, engine, fetch)
    assert kept["i-down"]["download"] == "https://x/olddl.zip", kept
    kept2, _ = apply_gate(unreadable, {}, engine, fetch)
    assert kept2["i-down"]["download"] == "https://x/newdl.zip", kept2
    news = newer_vcmi_releases(engine, fetch)
    assert [n["version"] for n in news] == ["1.8.0"], news
    assert newer_vcmi_releases(engine, lambda u: None) == []
    commit, later = "a" * 40, "b" * 40
    good = {"mod": "https://raw.githubusercontent.com/o/r/%s/m/mod.json" % commit, "download": "https://github.com/o/r/archive/%s.zip" % commit, "downloadSize": 2.5, "rulesNumber": "0011aabb",
            "version": "1.2", "license": "", "repository": "o/r", "branch": "vcmi-1.7", "commit": commit, "vetted": "2026-12-25", "by": "x"}
    with tempfile.TemporaryDirectory() as tmp:
        for name, value in (("m", good), ("n", dict(good, commit=later)), ("o", dict(good, rulesNumber=1))):
            with open(os.path.join(tmp, name + ".json"), "w", encoding="utf-8") as fh:
                json.dump(value, fh)
        held, problems = load_held(tmp)
    assert set(held) == {"m"} and len(problems) == 2, (held, problems)
    offered = offer_held({"m": dict(entry("new"), githubStars=3), "z": entry("ok")}, dict(held, gone=good))
    assert offered["m"] == {"mod": good["mod"], "download": good["download"], "downloadSize": 2.5, "rulesNumber": "0011aabb", "githubStars": 3} and offered["z"] == entry("ok") and "gone" not in offered
    unread, _ = apply_gate(offered, {"m": entry("ok", "olddl")}, engine, fetch)
    assert unread["m"]["download"] == good["download"]  # its mod.json cannot be read this time: the held version stays
    ask = "https://api.github.com/repos/o/r/commits/vcmi-1.7"
    assert moved_on(held, {ask: json.dumps({"sha": commit})}.get) == [] and moved_on(held, {}.get) == []
    news = moved_on(held, {ask: json.dumps({"sha": later})}.get)
    assert [(n["mod"], n["held"], n["newest"]) for n in news] == [("m", commit, later)], news
    loose = dict(good, download="https://github.com/o/r/archive/refs/heads/vcmi-1.7.zip")
    bare = {key: value for key, value in good.items() if key != "rulesNumber"}
    assert number_problems({"m": good, "z": entry("ok")}, own=True) == [] and len(number_problems({"m": loose})) == 1
    assert len(number_problems({"m": bare}, own=True)) == 1 and number_problems({"m": bare}) == []
    print("selftest: 19 checks pass")
    return 0


def build_list(spec, check, index, report):
    """One list from its index, entries and held versions. Returns False when it could not be made."""
    name = os.path.basename(spec["out"])
    entries, problems = {}, []
    for folder in spec["entries"]:
        found, bad = load_entries(folder)
        entries.update({k: v for k, v in found.items() if spec["own_pins"] or "pinned" not in v})
        problems += bad
    held, held_problems = load_held(os.path.join(ROOT, spec["held"]))
    problems += held_problems + number_problems(entries, own=True) + number_problems(held, own=True)
    if not problems:
        problems = verify_pins(entries, strict=check)
    if problems:
        print("%s: entries with problems:\n  %s" % (name, "\n  ".join(problems)))
        return False
    try:
        vcmi = load_vcmi(index)
    except (OSError, ValueError) as exc:
        print("%s: VCMI's index could not be read (%s); the list is left as it was" % (name, exc))
        return False
    # pins and DMB's own mark come only from DMB's entries, never through VCMI's index
    merged = {k.lower(): {key: value for key, value in v.items() if key not in ("codeSha256", "dmbEntry", "pinned", "rulesNumber")}
              if isinstance(v, dict) else v for k, v in vcmi.items()}
    old = open(spec["out"], encoding="utf-8").read() if os.path.exists(spec["out"]) else ""
    engine = spec["engine"]
    if not check:
        # a pinned entry is DMB's stand-in for a mod whose upstream build DMB's engine cannot run: when upstream's own entry runs on the engine again, the pin is let go
        for mod_id in sorted(entries):
            if "pinned" in entries[mod_id] and mod_id in merged and judge(merged[mod_id], engine, fetch_text)[0] == "ok":
                print("%s: upstream's entry runs on VCMI %s again; the pin is not used" % (mod_id, ".".join(map(str, engine))))
                del entries[mod_id]
    replaced = sorted(set(merged) & set(entries))
    held = {mod_id: entry for mod_id, entry in held.items() if mod_id not in entries}  # DMB's own entry goes first
    merged = offer_held(merged, held)
    # "dmbEntry" marks DMB's own entries, which DMB's launcher lists in its "DMB Mods" tab; a "pinned" entry is a community mod DMB keeps at a version its engine can run
    merged.update({mod_id: dict(entry, dmbEntry=True) if "pinned" not in entry else dict(entry) for mod_id, entry in entries.items()})
    if not check:
        try:
            previous = json.loads(old).get("availableMods", {}) if old else {}
        except ValueError:
            previous = {}
        merged, gated = apply_gate(merged, previous, engine, fetch_text)
        print("%s: engine gate (VCMI %s): %d mod(s) held back%s" % (name, ".".join(map(str, engine)), len(gated),
              "".join("\n  %s %s needs %s%s: %s" % (r["mod"], r["version"], r["needsMin"] or "-", " to " + r["needsMax"] if r["needsMax"] else "", r["action"]) for r in gated)))
        moved = moved_on(held, fetch_text)
        print("%s: %d mod(s) held at a tested version; the authors of %d have changed theirs since%s" % (name, len(held), len(moved), "".join("\n  %s %s: %s, now %s" % (m["mod"], m["version"], m["held"][:8], m["newest"][:8]) for m in moved)))
        report.extend(item for item in gated + moved if item not in report)
    problems = number_problems(merged)
    if problems:
        print("%s: the list would offer the same update again and again; nothing is written:\n  %s" % (name, "\n  ".join(problems)))
        return False
    text = json.dumps({"availableMods": dict(sorted(merged.items()))}, indent="\t", ensure_ascii=False) + "\n"
    print("%s: %d mods: %d from VCMI's index, %d DMB entries (%d replacing VCMI's own)%s"
          % (name, len(merged), len(vcmi), len(entries), len(replaced), "; " + ", ".join(replaced) if replaced else ""))
    if check:
        return True
    if text != old:
        with open(spec["out"], "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        print("%s written" % name)
    else:
        print("%s unchanged" % name)
    return True


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--vcmi-index", help="read this instead of VCMI's 1.7 index")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--gate-report", help="write the mods the engine gate held back to this JSON file")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    report = []
    results = [build_list(spec, args.check, args.vcmi_index if args.vcmi_index and spec["out"] == OUT else spec["index"], report) for spec in LISTS]
    if not args.check:
        newer = newer_vcmi_releases(LISTS[-1]["engine"], fetch_text)
        for item in newer:
            print("VCMI %s is out (%s); DMB runs on VCMI %s" % (item["version"], item["published"], item["engine"]))
        if args.gate_report:
            with open(args.gate_report, "w", encoding="utf-8") as fh:
                json.dump(report + newer, fh, indent=1)
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
