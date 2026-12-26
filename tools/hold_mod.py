"""Holds a mod at the version that was tested: writes held/<mod>.json, which build_catalog.py offers in place of the entry in VCMI's index.

A held version is an address with the commit in it, in the authors' own repository: it always gives the same files, whatever happens to the
branch or the release, and no copy of the mod is made. When the branch moves on, the catalog build opens an issue and players keep being
offered the held version until somebody has vetted the new one and runs this again.

    python tools/hold_mod.py MOD [--commit SHA] [--branch NAME] [--number HEX] [--by WHO] [--despite REASON] [--keep FOLDER]
    python tools/hold_mod.py --verify [MOD ...]      downloads held versions again and compares them with their files

--number: the rules number (rules_number.py) of the copy that was tested; another number stops it. --despite: offered although a check
speaks against it, with the reason on file. --keep: the archive stays in this folder.
"""
import argparse
import datetime
import json
import os
import re
import sys
import tempfile
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_catalog as catalog
import rules_number
import vet_mod

HELD = os.path.join(catalog.ROOT, "held")


def source_of(entry):
    """(repository, branch) of a list entry on GitHub; a release "1.7" is built from the branch vcmi-1.7 in VCMI's own mod repositories."""
    address = entry.get("download", "")
    repository = re.match(r"https://github\.com/([^/]+/[^/]+)/", address)
    if not repository:
        raise ValueError("the download is not on GitHub: %s" % address)
    branch = re.search(r"/archive/refs/heads/(.+)\.zip$", address)
    release = re.search(r"/releases/download/(\d+\.\d+)/", address)
    if branch:
        return repository.group(1), branch.group(1)
    if release:
        return repository.group(1), "vcmi-" + release.group(1)
    return repository.group(1), None


def newest_commit(repository, branch, fetch=catalog.fetch_text):
    text = fetch("https://api.github.com/repos/%s/commits/%s" % (repository, branch))
    try:
        return json.loads(text)["sha"] if text else None
    except (ValueError, KeyError, TypeError):
        return None


def download(address, path):
    request = urllib.request.Request(address, headers={"User-Agent": "dmb-catalog-gate"})
    size = 0
    with urllib.request.urlopen(request, timeout=300) as r, open(path, "wb") as fh:
        for chunk in iter(lambda: r.read(1 << 20), b""):
            size += len(chunk)
            if size > 1 << 30:
                raise ValueError("larger than 1 GB")
            fh.write(chunk)
    return size


def path_of(mod_id):
    return os.path.join(HELD, mod_id + ".json")


def load(mod_id):
    with open(path_of(mod_id), encoding="utf-8") as fh:
        return json.load(fh)


def hold(mod_id, args, listed):
    entry = listed[mod_id]
    before = load(mod_id) if os.path.exists(path_of(mod_id)) else None
    if before:
        repository, branch = before["repository"], before["branch"]
    else:
        repository, branch = source_of(entry)
    branch = args.branch or branch
    if not branch:
        raise ValueError("which branch? give --branch")
    commit = args.commit or newest_commit(repository, branch)
    if not commit or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("no commit for %s, branch %s" % (repository, branch))
    address = "https://github.com/%s/archive/%s.zip" % (repository, commit)
    with tempfile.TemporaryDirectory() as tmp:
        archive = os.path.join(args.keep or tmp, "%s-%s.zip" % (mod_id, commit[:8]))
        size = download(address, archive)
        found = vet_mod.problems_of(mod_id, archive, catalog.ENGINE_FALLBACK, set(listed), before)
        if found and not args.despite:
            print("%s: NOT held:\n  %s" % (mod_id, "\n  ".join(found)))
            return False
        path, values = vet_mod.modjson_in(archive)
        number = "%08x" % rules_number.of_zip(archive)
    if args.number and args.number != number:
        print("%s: NOT held: its number is %s, the tested copy's %s" % (mod_id, number, args.number))
        return False
    result = {
        "mod": "https://raw.githubusercontent.com/%s/%s/%s" % (repository, commit, path.split("/", 1)[1]),
        "download": address, "downloadSize": round(size / 1048576, 2), "rulesNumber": number, "version": str(values.get("version", "")),
        "license": values.get("licenseName", ""), "repository": repository, "branch": branch, "commit": commit,
        "vetted": datetime.date.today().isoformat(), "by": args.by}
    if args.despite:
        result["despite"] = "; ".join(found) + ": " + args.despite
    os.makedirs(HELD, exist_ok=True)
    with open(path_of(mod_id), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(result, indent="\t", ensure_ascii=False) + "\n")
    print("%s: held at %s, commit %s, number %s, %.2f MB" % (mod_id, result["version"], commit[:8], number, result["downloadSize"]))
    return True


def verify(mod_ids):
    good = True
    for mod_id in mod_ids:
        held = load(mod_id)
        with tempfile.TemporaryDirectory() as tmp:
            archive = os.path.join(tmp, "m.zip")
            download(held["download"], archive)
            number = "%08x" % rules_number.of_zip(archive)
            path, values = vet_mod.modjson_in(archive)
        text = catalog.fetch_text(held["mod"])
        same = number == held["rulesNumber"] and str(values.get("version", "")) == held["version"] and text is not None and vet_mod.lenient(text) == values
        good = good and same
        print("%s: %s" % (mod_id, "as held" if same else "NOT as held (number %s, version %s, mod.json %s)" % (number, values.get("version"), "read" if text else "not read")))
    return good


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("mods", nargs="*")
    ap.add_argument("--verify", action="store_true")
    for name in ("--commit", "--branch", "--number", "--despite", "--keep"):
        ap.add_argument(name)
    ap.add_argument("--by", default="DMB Dev")
    args = ap.parse_args(argv)
    if args.verify:
        return 0 if verify(args.mods or sorted(n[:-5] for n in os.listdir(HELD) if n.endswith(".json"))) else 1
    if len(args.mods) != 1:
        ap.print_help()
        return 2
    listed = {k.lower(): v for k, v in catalog.load_vcmi(catalog.OUT).items()}
    try:
        return 0 if hold(args.mods[0], args, listed) else 1
    except (KeyError, ValueError, OSError) as exc:
        print("%s: NOT held: %s" % (args.mods[0], exc))
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
