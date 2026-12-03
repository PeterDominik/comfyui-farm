# 0085. The farm's Automates written to ShotGrid by the pipeline's client, and listed across shows

Date: 2026-12-03. Status: accepted.

## Context

Decision 0084 builds and tries a Daiquiri Automate on the dashboard but writes nothing. Peter
wants *Publish* to create it in ShotGrid the way the right-click menu's items are made, as
Approved straight away (3 December), and a page listing every show's farm Automates, from which
one can be copied to another show.

The manager's own ShotGrid script is read only, and should stay so. The pipeline's client
(`rdo_publish_pipeline`) may write, but lives in the studio's rez environment, not in the
farm's Python. The menu's sync already solved this (decision 0067): the manager runs a small
standalone tool in a clean login shell, in the pipeline's environment.

Daiquiri runs every Approved Automate whose conditions match, with the pipeline's
permissions. Anything written with the farm's graph as its process is a command run on a
pipeline blade, so the writing side checks again what the builder checked.

## Decision

- **Publishing is a second switch,** `shotgrid.automate.publish`, off by default, so the
  builder can be used (and its options copied by hand) before the farm writes to ShotGrid.
- **`tools/sg_daiquiri.py` writes,** with the pipeline's client, as `tools/sg_ami.py` does for
  the menu (whose client code it reuses). The manager writes what to do to a JSON file in its
  data folder and runs `shotgrid.automate.command` in a clean login shell (the show's context,
  rez by its full path, the tool with `--apply`). The tool's last line, `RESULT: <json>`, says
  how it went, and the manager passes on the tool's reason when it refuses.
- **The tool only touches the farm's Automates:** CustomEntity23 whose `sg_process` is the
  farm's graph. It checks again the options (they must start with `--workflow` and hold nothing
  a shell reads as a command), the name and description (no shell characters, plain ASCII), the
  show's project, the status (one the site has) and the name (one per show).
- **Approved straight away,** with the artist as its job owner (a HumanUser, by login; text
  where the site keeps it so). Hold sets `shotgrid.automate.hold_status` (`hld`), Approve sets
  `apr` again, Delete retires it (ShotGrid keeps it in its trash).
- **Only its owner changes it:** Edit, Hold, Approve and Delete are for its job owner, the
  logins in `shotgrid.automate.admins`, and the farm's admins. With no API keys the manager
  trusts the user name the dashboard sends (as everywhere in the pilot), so this keeps
  people from changing each other's by mistake, not by intent.
- **Published lists them** with the manager's own read-only script (`sg_process` is the
  farm's graph, every show), each with the form that wrote it, read back from its options
  (`options_of()`, `spec_of()`: literals only, nothing run). *Edit* opens that form in New and
  saves the changes to the same Automate; *Copy to…* opens it for another show as a new
  Automate, its sequences cleared, since sequences belong to a show. An Automate whose options
  weren't written by the farm is listed, and can be held or deleted, but not edited here.

## Consequences

Writing to ShotGrid needs the same environment as the menu's sync on the manager's machine
(the pipeline's context and rez); without it, Publish says the command failed and the manager's
log has the tool's output. Hold's status code is the one guess here: if Rodeo's site has no
`hld` for CustomEntity23, the tool says which statuses it has, and `hold_status` is set to the
right one. `tests/test_sg_daiquiri.py` and `tests/test_automate_publish.py` hold this, against
a stand-in site.
