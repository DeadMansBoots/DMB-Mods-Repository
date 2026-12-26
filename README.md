# DMB-Mods-Repository

This is the list of mods that [Dead Man's Boots (DMB)](https://github.com/DeadMansBoots/Dead-Mans-Boots) offers in its launcher. Every mod on it installs and updates from the launcher. The list is the community's Heroes III mods, brought up to date every two hours, plus the mods made for DMB. A mod whose newest version needs a newer game engine than DMB runs on is not offered: the list keeps the last copy that runs, and an issue here says which mod and why. Some mods are held at a version that was tested with DMB: when their authors change them, an issue opens here, and the list moves on once the new version has been tested. The mods themselves stay with their authors; each entry here points to where its author publishes it.

Anyone can add a mod by pull request, and a mod that carries program code is listed with a fingerprint of that code, so DMB runs that exact code and no other.

## Adding a mod

1. Publish the mod in its own repository, with a `mod.json` and a zip of the mod that can be downloaded without signing in (a GitHub release works).
2. Open a pull request that adds one file, `entries/<mod-id>.json`, in the format described in [entries/README.md](entries/README.md).
3. The pull request's check tells you if the entry is incomplete. Merging it starts a rebuild of the list, and the mod appears in DMB's launcher when that finishes, a few minutes later.

A mod that brings code runs in DMB only when its entry here pins that code with `codeSha256`. `python tools/addon_hash.py --zip <mod>.zip` prints the pin, and the check downloads your zip to confirm it. How such a mod is built is in DMB's [addon guide](https://github.com/DeadMansBoots/Dead-Mans-Boots/blob/dmb/docs/modders/DMB_Addons.md).

Every mod comes in this way, including the ones DMB's own team makes.

## What is in this repository

| File | What it is |
|---|---|
| `dmb-1.7.json` | The mod list the launcher shows: VCMI's official index merged with DMB's entries. Generated; do not edit by hand. VCMI 1.7's format: `availableMods` maps each mod's id to its `mod` (the URL of its mod.json), `download` (the URL of its zip), `downloadSize` (in megabytes) and `screenshots`, plus an optional `descriptionURL`. |
| `entries/` | DMB's own entries, one file per accepted mod (see `entries/README.md`). A mod is submitted as a pull request adding its file; merging it is the acceptance. |
| `held/` | Mods held at a tested version, one file per mod, written by `tools/hold_mod.py`: the address with the commit in it, and a number for the mod's rule files (`tools/rules_number.py`). DMB's launcher offers an update when an installed copy has the same version number and other rule files. |
| `tools/build_catalog.py` | The merge. When an id is in both, DMB's entry wins. If VCMI's index cannot be read, the last good list stays. |
| `.github/workflows/build-catalog.yml` | Runs the merge every two hours and whenever an entry changes, checks every mod's newest mod.json against the engine DMB runs on (the engine gate, in `tools/build_catalog.py`), opens an issue for each mod the gate held back, and commits the list only when it changed; checks every pull request's entries. Nobody curates VCMI's mods by hand. |
| `dmb-updates.json` | The launcher's update notice. `version` is the newest DMB release, `updateType` is minor, major or critical (the launcher colours it gray, orange or red), `changeLog` is shown as text, and `downloadLinks` gives the download page (`other`, or `windows`, `macos`, `linux`, `android` or `ios` for one platform). The launcher shows it only to builds whose own version is listed in `history`, so a new release adds the previous versions there. |

DMB's launcher reads the list as its one mod repository, and the notice as its update check:

    https://raw.githubusercontent.com/DeadMansBoots/DMB-Mods-Repository/main/dmb-1.7.json
    https://raw.githubusercontent.com/DeadMansBoots/DMB-Mods-Repository/main/dmb-updates.json

The launcher's rules for both files are in VCMI's source: `launcher/modManager/cmodlistview_moc.cpp`
(the mod list) and `launcher/updatedialog_moc.cpp` (the update notice).

## License

This repository's own files, the merge tool, the entry format and these docs, are under the [MIT license](LICENSE). The entries that come from VCMI's index are VCMI's, from [vcmi/vcmi-mods-repository](https://github.com/vcmi/vcmi-mods-repository), and every mod belongs to its authors.
