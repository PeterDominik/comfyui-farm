"""Adds the AI Farm panel to your own Mari: a start-up script in your Mari Scripts folder that puts the
shared client on Mari's Python path and adds the AI Farm menu. Run it once, from the farm's shared folder:

    python3 /rdo/bank/comfy_farm/client/mari/install_for_me.py            # add
    python3 /rdo/bank/comfy_farm/client/mari/install_for_me.py --remove   # take it out again

Restart Mari afterwards: AI Farm is in the menu bar. Safe to run again: the script is rewritten in place.
Standard library only, and Python 3.6 syntax: the pipeline shell's python3 is 3.6 (Rocky 8), like the
Nuke and Houdini installers'."""

import os
import sys

SCRIPT = "comfyfarm_ai_farm.py"
MARK = "# AI Farm panel (install_for_me.py)"


def scripts_dir(home: str, windows: bool = os.name == "nt") -> str:
    """Where Mari runs a user's start-up scripts from: ~/Mari/Scripts, Documents\\Mari\\Scripts on Windows."""
    if windows:
        return os.path.join(home, "Documents", "Mari", "Scripts")
    return os.path.join(home, "Mari", "Scripts")


def script_text(client_dir: str) -> str:
    """The start-up script: the shared client and its Mari folder on the path, then the menu."""
    client_dir = client_dir.replace("\\", "/")
    return "\n".join([
        MARK,
        "import sys",
        "",
        "for _path in ({!r}, {!r}):".format(client_dir, client_dir + "/mari"),
        "    if _path not in sys.path:",
        "        sys.path.append(_path)",
        "",
        "import comfyfarm_mari",
        "",
        "comfyfarm_mari.install_menu()",
        "",
    ])


def main(argv: list, home: str = None, env=os.environ) -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    client_dir = os.path.dirname(here)
    folder = scripts_dir(home or os.path.expanduser("~"))
    path = os.path.join(folder, SCRIPT)
    if "--remove" in argv:
        if not os.path.isfile(path):
            print("Nothing to remove: {} isn't there.".format(path))
            return 0
        os.remove(path)
        print("Removed the AI Farm panel ({}). Restart Mari.".format(path))
        return 0
    os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(script_text(client_dir))
    print("Added the AI Farm panel to Mari ({}). Restart Mari: it's under AI Farm in the menu bar.".format(path))
    if env.get("MARI_SCRIPT_PATH"):
        print("MARI_SCRIPT_PATH is set ({}): if Mari doesn't read {} with it, copy {} into one of its folders."
              .format(env["MARI_SCRIPT_PATH"], folder, SCRIPT))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
