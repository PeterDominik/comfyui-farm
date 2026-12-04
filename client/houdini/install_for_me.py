"""Adds the ComfyFarm panel to your own Houdini: a package file (comfyfarm.json) in your
Houdini preferences pointing at this folder. Run it once, from the farm's shared folder:

    python3 /rdo/bank/comfy_farm/client/houdini/install_for_me.py            # add
    python3 /rdo/bank/comfy_farm/client/houdini/install_for_me.py --remove   # take it out again

It goes into every Houdini version you have preferences for (start Houdini once first, or
name one: --version 20.0). Restart Houdini afterwards: ComfyFarm is in the main menu bar.
Safe to run again. Standard library only, and Python 3.6 syntax: the pipeline shell's python3
is 3.6 (Rocky 8), like the Nuke installer's."""

import glob
import json
import os
import sys

PACKAGE = "comfyfarm.json"


def package(client_dir: str) -> dict:
    """The package: this folder on HOUDINI_PATH (menu, Python Panel), the shared client and
    this folder on PYTHONPATH."""
    client_dir = client_dir.replace("\\", "/")
    return {
        "env": [
            {"COMFYFARM_CLIENT": client_dir},
            {"PYTHONPATH": {"value": "$COMFYFARM_CLIENT", "method": "append"}},
            {"PYTHONPATH": {"value": "$COMFYFARM_CLIENT/houdini", "method": "append"}},
        ],
        "hpath": "$COMFYFARM_CLIENT/houdini",
    }


def pref_dirs(home: str, version=None, env=os.environ) -> list:
    """Houdini's preference folders for this user: $HOUDINI_USER_PREF_DIR, else every
    ~/houdiniX.Y (Linux), ~/Documents/houdiniX.Y (Windows), ~/Library/Preferences/houdini/X.Y
    (macOS). With `version`, that one (made on Linux/Windows if it isn't there yet)."""
    if env.get("HOUDINI_USER_PREF_DIR"):
        return [env["HOUDINI_USER_PREF_DIR"].replace("__HVER__", version or "")]
    roots = [home, os.path.join(home, "Documents")]
    if version:
        mac = os.path.join(home, "Library", "Preferences", "houdini", version)
        for d in [os.path.join(r, f"houdini{version}") for r in roots] + [mac]:
            if os.path.isdir(d):
                return [d]
        return [os.path.join(roots[1] if os.name == "nt" else home, f"houdini{version}")]
    found = []
    for r in roots:
        found += sorted(d for d in glob.glob(os.path.join(r, "houdini[0-9]*.[0-9]*")) if os.path.isdir(d))
    found += sorted(glob.glob(os.path.join(home, "Library", "Preferences", "houdini", "[0-9]*.[0-9]*")))
    return found


def main(argv: list) -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    client_dir = os.path.dirname(here)
    at = argv.index("--version") + 1 if "--version" in argv else None
    version = argv[at] if at is not None and at < len(argv) else None
    dirs = pref_dirs(os.path.expanduser("~"), version)
    if not dirs:
        print("No Houdini preferences found: start Houdini once, or name its version (--version 20.0).")
        return 1
    for d in dirs:
        path = os.path.join(d, "packages", PACKAGE)
        if "--remove" in argv:
            if os.path.exists(path):
                os.remove(path)
                print(f"Removed the ComfyFarm panel from {d}. Restart Houdini.")
            else:
                print(f"Nothing to remove in {d}.")
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(package(client_dir), fh, indent=2)
            fh.write("\n")
        print(f"Added the ComfyFarm panel to {d} ({client_dir}). "
              "Restart Houdini: it's under ComfyFarm in the menu bar.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
