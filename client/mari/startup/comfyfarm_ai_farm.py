"""AI Farm's start-up script for Mari, for a studio whose launcher sets MARI_SCRIPT_PATH (Mari then reads no user
Scripts folder). Add this folder to the variable, after the pipeline's own:

    MARI_SCRIPT_PATH=<pipeline's folders>:/rdo/bank/comfy_farm/client/mari/startup     (';' on Windows)

Mari runs it at start: it puts the shared client and client/mari on the path and adds the AI Farm menu
(decision 0350). It finds them from its own place, so the folder may be any copy of the client."""

import os
import sys


def _client_dir():
    """The shared client folder: two up from this script, found by its own path or, where Mari runs it without
    one, by the MARI_SCRIPT_PATH folder that holds it."""
    here = globals().get("__file__")
    folders = [os.path.dirname(os.path.abspath(here))] if here else []
    folders += [f for f in os.environ.get("MARI_SCRIPT_PATH", "").split(os.pathsep) if f]
    for folder in folders:
        client = os.path.normpath(os.path.join(folder, "..", ".."))
        if os.path.isfile(os.path.join(folder, "comfyfarm_ai_farm.py")) and \
                os.path.isfile(os.path.join(client, "mari", "comfyfarm_mari.py")):
            return client
    return None


def _start():
    client = _client_dir()
    if client is None:
        print("[comfyfarm] AI Farm: couldn't find the client beside this start-up script; the menu isn't added.")
        return
    for path in (client, os.path.join(client, "mari")):
        if path not in sys.path:
            sys.path.append(path)
    import comfyfarm_mari
    comfyfarm_mari.install_menu()


_start()
