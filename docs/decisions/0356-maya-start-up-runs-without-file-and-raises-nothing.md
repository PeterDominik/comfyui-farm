# 0356. Maya's start-up script runs without __file__ and raises nothing

Date: 2026-12-18. Status: accepted.

## Context

Maya 2025 runs each `userSetup.py` on its Python path with `execfile(path, __main__.__dict__)`, all of them inside one
`try` (`maya.app.startup.basic.executeUserSetup`, as Peter's Maya 2025.3 shows it). In that namespace `__file__` is
not the script's, so the client's `userSetup.py` (0354), which found the client from `__file__`, put the wrong folders
on the path and the menu never appeared. An exception from it would also have stopped every `userSetup.py` after it.

## Decision

`client/maya/scripts/userSetup.py` finds its folder from its own code object's file name, or else from the folder
on `sys.path` that has `../comfyfarm_maya.py` beside it, never from `__file__`. All of it runs in one function under
one `try`, and it prints rather than raises.

## Consequences

`tests/test_maya.py` runs the script as Maya does. Any other start-up file the farm adds for a DCC that execs it
should not rely on `__file__` either.
