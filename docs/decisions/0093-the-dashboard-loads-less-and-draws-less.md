# 0093. The dashboard loads less and draws less

Date: 2026-12-04. Status: accepted.

## Context

Peter asked on 3 December whether the dashboard could be faster and snappier. Measured against a
stand-in farm, most of what it spent went to work nobody saw:

- **The queue's table was rebuilt whole** on every live update, and every second while a job ran,
  whatever tab was open. With the 500 jobs the *All* filter holds, that is about 15 ms of script a
  time on a fast machine, plus the layout, and a rebuilt row loses the pointer's hover and a
  selection. The Machines table was rebuilt with it.
- **Opening the page read what most visits never open:** the Automate tab's options for the last
  show (ShotGrid) and the Automate it builds, and the Published list (ShotGrid, every show) when
  that page was the last one open.
- **The jobs were refreshed one request after another** every 15 seconds, also in a browser tab
  in the background, and only after the workflows and the menus had loaded.
- **Nothing was compressed:** about 470 KB of text a load (the page and its scripts 320 KB, the
  workflows and the menus 95 KB, the rest JSON), about 115 KB gzipped.

## Decision

- **The queue's table is drawn while the Queue tab is open, and only where a job changed**
  (`static/queue.js`). Each job's rows (its row, and its details while open) are kept as the HTML
  they were drawn from; a job whose HTML changed is drawn again on its own, and the whole table
  only when the list changed (a job in or out, its order, a filter). Opening the tab draws it.
  The counts in the header (jobs active, machines online) are kept up to date on every tab. The
  Machines table is drawn while its page is open, the same way it was before (whole).
- **The running jobs' times tick** only while the Queue tab is open and the browser tab is seen.
- **The Automate tab reads ShotGrid when it opens:** the page asks only whether Automates are on,
  to show the tab; the show's options and the Published list come when the tab (or that page)
  is opened.
- **The jobs, the machines and the run times are asked for together,** at start while the
  workflows and menus load, then every 15 s, but not while the browser tab is in the background
  (the live updates keep the jobs meanwhile); coming back to it refreshes them.
- **The manager gzips its text** for a browser that takes it: the page, its scripts, and the
  API's JSON and CSV over 1 KB. A job's preview movie, the workflows' pictures, the fonts and the
  logo are compressed already (and a movie is read in ranges), so they pass as they are,
  whatever the installed Starlette would leave out on its own.

## Consequences

Nothing on the page looks different. A live update now costs a few milliseconds instead of a
redraw of every job, and a hover, a selection or an unfolded traceback in the queue stay as they
are while other jobs change. A page that only ever shows the Submit tab no longer reads ShotGrid
for Automates. `tests/test_dashboard_speed.py` holds this.
