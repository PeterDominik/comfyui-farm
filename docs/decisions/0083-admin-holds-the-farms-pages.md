# 0083. The artist's tabs, then Admin with the farm's own pages behind one switch

Date: 2026-12-03. Status: accepted.

## Context

The dashboard's header had grown to nine tabs: Submit, Batch, Queue, Machines, Run times, Usage,
Alerts, Policy and Spend. On a laptop the last ones were cut off. Most of them are for whoever
runs the farm; an artist submitting a job needs three. Peter asked for fewer tabs: Submit, Batch,
Automate (to come), Queue and Admin, with Admin taking the rest.

A side menu inside Admin was drawn first. Peter found it a long way for the mouse from the tabs
at the top. Side menus suit apps with many sub-pages (eight or more, or a list that keeps
growing), and cost about 240 px of width on every page, which the Machines and Usage tables
need.

## Decision

- **The header has the artist's tabs, then Admin:** Submit, Batch, Queue, Admin. Queue also shows
  how many machines are online, as that is what tells an artist why a job waits. Automate comes
  in its own pull request.
- **Admin's pages sit behind one switch,** a row of three groups above the page's title, near the
  tab that opened it: Machines and Run times (the farm), Usage and Spend (costs), Policy and
  Alerts (rules). The pages are unchanged and keep their full width and their own switches. A
  page that is switched off (Spend, Policy, Alerts) is left out, and a group with none is hidden.
- **Admin opens the page last open there,** Machines the first time, remembered in that browser.
- **Old links still work:** `/#machines`, `/#usage` and the others open their page inside Admin.
  The red alerts chip in the header opens Admin › Alerts.
- The machines table scrolls inside its box on a phone instead of widening the page.

## Consequences

A tab's sub-pages are a switch near its title, the way Batch picks where its rows come from;
Automate will do the same. If Admin outgrows one row, the switch can become two rows (group,
then page) without moving. `tests/test_dashboard_look.py` (`AdminPages`) holds this.
