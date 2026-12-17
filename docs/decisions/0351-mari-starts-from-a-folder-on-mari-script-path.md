# 0351. Mari starts AI Farm from a folder on MARI_SCRIPT_PATH

Date: 2026-12-17. Status: accepted.

## Context

Decision 0350's installer writes a start-up script into the artist's `~/Mari/Scripts`. Mari reads that folder only
when `MARI_SCRIPT_PATH` is unset, and Rodeo's launcher sets it (Extension Pack, `rdo_mari_tools`), so on Peter's
workstation the menu never appeared. Run by hand in the Python console, the client worked.

## Decision

- The client has a start-up folder, `client/mari/startup/`, holding one script that puts `client/` and
  `client/mari` on the path and adds the AI Farm menu. It finds the client from its own path, or from the
  `MARI_SCRIPT_PATH` folder that holds it where Mari runs it without `__file__`.
- That folder goes on `MARI_SCRIPT_PATH`, after the pipeline's own, in Mari's rez package: as the Houdini package
  puts the client on `HOUDINI_PATH`.
- The installer still writes the user script where the variable is unset. Where it is set, it writes nothing,
  prints the line to add and a console one-liner for the session, and exits 1.
- `install_menu()` adds the menu once a session, so both start-up scripts together don't double it.

## Consequences

Every artist gets the menu once the rez package carries the line; until then it is a console line per session. The
folder is found from the variable only by name (`comfyfarm_ai_farm.py` beside `../comfyfarm_mari.py`).
