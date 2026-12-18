"""Adds the AI Farm panel to your own Maya: a module file (comfyfarm.mod) in your Maya modules folder pointing at this
folder. Maya then runs this folder's scripts/userSetup.py, which puts the shared client on Python's path and adds the
AI Farm menu. Run it once, from the farm's shared folder:

    python3 /rdo/bank/comfy_farm/client/maya/install_for_me.py            # add
    python3 /rdo/bank/comfy_farm/client/maya/install_for_me.py --remove   # take it out again

Restart Maya afterwards: AI Farm is in the main menu bar. Safe to run again: the file is rewritten in place.

Maya reads ~/maya/modules (Documents\\maya\\modules on Windows, ~/Library/Preferences/Autodesk/maya/modules on macOS),
or $MAYA_APP_DIR/modules where that is set. Where a launcher sets MAYA_MODULE_PATH, Rodeo's does, add this folder's
modules/ to it instead, in Maya's rez package (decision 0355): its comfyfarm.mod names this folder by a relative path,
so it works wherever the bank is mounted. Standard library only, and Python 3.6 syntax: the pipeline shell's python3 is
3.6 (Rocky 8), like the Nuke, Houdini and Mari installers'."""

import os
import sys

MODULE = "comfyfarm.mod"


def module_text(here: str) -> str:
    """The module: this folder its root (its scripts/ on Maya's script and Python paths), any Maya version."""
    return "+ AIFarm 1.0 {}\n".format(here.replace("\\", "/"))


def modules_dir(home: str, env=os.environ, platform: str = sys.platform) -> str:
    """The user's Maya modules folder."""
    if env.get("MAYA_APP_DIR"):
        return os.path.join(env["MAYA_APP_DIR"], "modules")
    if platform.startswith("win"):
        return os.path.join(home, "Documents", "maya", "modules")
    if platform == "darwin":
        return os.path.join(home, "Library", "Preferences", "Autodesk", "maya", "modules")
    return os.path.join(home, "maya", "modules")


def module_path_note(here: str, folder: str, env=os.environ) -> str:
    """What to say where a launcher sets MAYA_MODULE_PATH: its Maya may not read the user's folder, and the farm's own
    modules folder, which holds the same module, can be put on the variable instead. '' where it is already there,
    or where the variable isn't set."""
    paths = {os.path.normpath(p) for p in (env.get("MAYA_MODULE_PATH") or "").split(os.pathsep) if p}
    ours = os.path.join(here, "modules")
    if not paths or os.path.normpath(folder) in paths or os.path.normpath(ours) in paths:
        return ""
    return ("MAYA_MODULE_PATH is set ({}), so a launcher starts this Maya and it may not read {}.\n"
            "If AI Farm isn't in the menu bar after a restart, append the farm's modules folder to it, in Maya's rez\n"
            "package or the environment Maya starts in:\n\n"
            "    MAYA_MODULE_PATH=$MAYA_MODULE_PATH{}{}\n").format(env["MAYA_MODULE_PATH"], folder, os.pathsep,
                                                                  ours.replace("\\", "/"))


def main(argv: list, home: str = None, env=os.environ) -> int:
    if [a for a in argv if a != "--remove"]:
        # --help included: an unknown word must not install anything.
        print("Usage: install_for_me.py [--remove]\n  Adds AI Farm to Maya's menu bar for you; --remove takes it out.")
        return 2
    here = os.path.dirname(os.path.abspath(__file__))
    folder = modules_dir(home or os.path.expanduser("~"), env)
    path = os.path.join(folder, MODULE)
    if "--remove" in argv:
        if not os.path.isfile(path):
            print("Nothing to remove: {} isn't there.".format(path))
            return 0
        os.remove(path)
        print("Removed the AI Farm panel ({}). Restart Maya.".format(path))
        return 0
    os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(module_text(here))
    print("Added the AI Farm panel to Maya ({}). Restart Maya: it's under AI Farm in the menu bar.".format(path))
    note = module_path_note(here, folder, env)
    if note:
        print(note)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
