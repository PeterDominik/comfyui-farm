# 0213. Submit's workflow cards a page at a time, the artists' first

Date: 2026-12-04. Status: accepted.

## Context

Decision 0079 put a card for each of the picked task's workflows under Submit's pickers. Decision
0204 then added a hundred ports of ComfyUI's templates, hidden from artists, most of them in Image:
the dashboard's Submit, which lists hidden workflows too, drew 105 cards there, and the two
artists use were lost among them. In round 5 of his feedback Peter asked for a limit, with a scroll or
pages, so the page isn't cluttered. He approved it drawn on the canvas (board Submit5).

## Decision

- **Two rows a page.** A task's cards fill two rows, as many a row as the grid's width takes,
  with page buttons under them: the first and last page, this one and those either side, a gap
  for the rest. Pages and not a scroll: a page keeps the form under the cards where it was, and a
  page button says how far there is to go.
- **The picked workflow's page.** Picking a workflow, from the menus, a card, the search or a
  link, opens the page that holds it. A wider or narrower window keeps the first card shown.
- **Artists' workflows first.** A task's workflows are ordered the ones artists see, then those
  hidden from them, each kept in the catalogue's order. The Workflow menu follows the same order,
  so a task picked with no workflow opens on an artist's.
- **Hidden shows on the picture.** A hidden workflow's card is tagged *Hidden from artists* on its
  picture, where *Off-site* already sits, rather than in its name; the Workflow menu, which has no
  picture, still says "(hidden from artists)".

## Consequences

A task that fits one page shows no page buttons. Batch shows only the picked workflow's card
(decision 0082) and is unchanged.
`catalogPages`, `catalogArtistsFirst` and `catalogCardLabel` touch no page;
`tests/test_dashboard_catalog.py` (`Pages`) holds them.

Later: decision 0253 shows the picked workflow alone in place of the cards.
