"""AI Farm's start-up in Maya (client/maya/scripts, which the module file comfyfarm.mod puts on Maya's script path):
the shared client on Python's path, then the AI Farm menu once Maya's main window is there. Maya runs every
userSetup.py on its Python path, so an artist's own is left as it is."""

import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))
for _path in (os.path.dirname(os.path.dirname(_here)), os.path.dirname(_here)):     # client/, client/maya
    if _path not in sys.path:
        sys.path.append(_path)

try:
    import maya.utils
    maya.utils.executeDeferred("import comfyfarm_maya; comfyfarm_maya.install_menu()")
except Exception as _e:   # noqa: BLE001 - a broken farm client must not stop Maya starting
    print("[comfyfarm] the AI Farm menu wasn't added: %s" % _e)
