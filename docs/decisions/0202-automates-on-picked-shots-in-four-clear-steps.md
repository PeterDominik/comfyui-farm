# 0202. Automates on picked shots, in four clear steps

Date: 2026-12-04. Status: accepted.

## Context

In round 4 of his feedback Peter asked three things of the Automate tab: to run Daiquiri on
some shots of a sequence, not always the whole sequence; to keep the context type and the
publish-flow tokens open instead of under *More*; and to set its four steps clearly apart, the
page having a lot of text. He approved them drawn on the canvas (board Automate4).

Daiquiri's trigger context is a list of regular expressions, each compared from the start of
the Version's context name (its shot) and of its show's name (decision 0084). The farm writes
it: `301011_` for every shot of sequence 301011.

## Decision

- **A picked sequence takes all its shots, or the ones picked.** Its box says which, with *All
  shots* or *Pick shots*; picking lists the sequence's shots from ShotGrid as chips, with a
  search. The form sends them as `shots`; a picked shot is written to the context as its name
  and `$`, its end (`hm151_1290$`), so it matches that shot and no other (not `hm151_12900`, not
  `hm151_1290b`). A sequence with picked shots gets none added later, and the page says so;
  one taken whole still does (`hm152_`).
- **What the farm checks:** a picked shot must belong to a picked sequence and be one of its
  shots in ShotGrid. Reading an Automate back (`spec_of`, for *Edit* and *Copy to…*) turns
  each `name$` into a picked shot of its sequence. Copying to another show drops them.
- **The publish tool takes a `$` at the end of a context's pattern, and only there.** It refused
  any `$` in the text fields, which a shell could read; a `$` at the end of a word, before a
  space or the end, is never expanded, and the options, the only text Daiquiri pastes into its
  shell, still refuse it.
- **The context type and the publish-flow tokens are always shown,** in step 1 with a line of
  help each.
- **Each step is a card:** the panel's background and a border, a big gold number (01 to 04),
  "Step 1 of 4" above its title in the titles' type, and on the right what it comes to so far
  (step 1: statuses · steps · publish type · how many shots; step 2: the workflow, the daily,
  dry run). The fourth, which publishes, is edged in gold. The small circled numbers are gone.

## Consequences

The options for a show now carry each sequence's shot names (`names`), a few kB more on a big
show, gzipped (decision 0093). Daiquiri's reading of `$` is a regular expression's end, as the
farm's own `matches()` reads it; it needs checking once at the studio with a dry-run Automate on
one shot. `tests/test_automate.py`, `tests/test_automate_publish.py`, `tests/test_sg_daiquiri.py`
and `tests/test_dashboard_automate.py` hold this.
