"""AI Farm's start-up in Maya (client/maya/scripts, which the module file comfyfarm.mod puts on Maya's script path):
the shared client on Python's path, then the AI Farm menu once Maya's main window is there. Maya runs every
userSetup.py on its Python path, so an artist's own is left as it is.

Maya runs each userSetup.py with execfile into __main__'s namespace, where __file__ is not this file, and in one try
block for all of them: whatever this one raises would stop every userSetup.py after it. So it finds its folder from
its own code object, or from Python's path, and raises nothing (decision 0356)."""


def _comfyfarm_start():
    import os
    import sys

    def _here():
        try:
            import inspect
            name = inspect.currentframe().f_code.co_filename
            if os.path.basename(name) == "userSetup.py" and os.path.isfile(name):
                return os.path.dirname(os.path.abspath(name))
        except Exception:   # noqa: BLE001 - no frames in this Python: Python's path instead
            pass
        for path in sys.path:   # the module puts client/maya/scripts there
            if os.path.isfile(os.path.join(path, os.pardir, "comfyfarm_maya.py")):
                return os.path.abspath(path)
        return None

    here = _here()
    if here is None:
        print("[comfyfarm] the AI Farm menu wasn't added: client/maya/scripts isn't on Python's path")
        return
    for path in (os.path.dirname(os.path.dirname(here)), os.path.dirname(here)):     # client/, client/maya
        if path not in sys.path:
            sys.path.append(path)
    import maya.utils
    maya.utils.executeDeferred("import comfyfarm_maya; comfyfarm_maya.install_menu()")


try:
    _comfyfarm_start()
except Exception as _e:   # noqa: BLE001 - a broken farm client must not stop Maya, nor the userSetup.py after it
    print("[comfyfarm] the AI Farm menu wasn't added: %s" % _e)
