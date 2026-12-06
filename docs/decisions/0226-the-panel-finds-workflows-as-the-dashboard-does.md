# 0226. The panel finds workflows as the dashboard does

Date: 2026-12-04. Status: accepted.

## Context

The dashboard picks a workflow with a search (a list of pictures under the field), the three
menus Provider > Task > Workflow (decision 0054) and the picked task's workflows as picture
cards (decision 0079). The Nuke and Houdini panel had only the three menus, so artists had to
know where a workflow sits, among more than a hundred. Peter approved a mockup of the panel on
the dashboard canvas on 2026-12-04.

## Decision

The panel's Submit tab gets, above the menus, a *Find a workflow* field whose list floats over
the form: each hit's picture, name and place in the menus; ↑ ↓, Enter, Escape and a click as on
the dashboard. The search is the dashboard's (`catalog.js` `catalogSearch`), ported to
`PanelModel.search`: every word typed in the name, label, description, task or provider; a
label that starts with the text first, then by how many words the label lacks.

Under the menus, the picked task's workflows as pictures, three across and two rows a page,
artists' first; a click picks one. The card under them shows the picked one's picture, where
it is in the menus and its name, then the card text as before.

Pictures come from the farm's thumbnail endpoint through a new client call,
`thumbnail(name)` (bytes, None when there is none). The panel asks for the ones it shows in
the background, in one thread per batch, and keeps them for the session, so the panel never
waits on them. A Qt without the WebP image plugin, or a farm without the endpoint, shows
"no preview yet".

## Consequences

- Nuke and Houdini get the same picker: it is the shared panel.
- With a farm too old for the menus, the search, grid and picture are hidden and the plain
  list stays, as before.
- The search's rules are in two places (catalog.js and the panel); a change to one is made to
  both.

Later: decision 0253 shows the picked workflow alone in place of the cards.
