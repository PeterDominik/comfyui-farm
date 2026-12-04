# 0207. A decision record takes its pull request's number

Date: 2026-12-04. Status: accepted.

## Context

Records were numbered in turn: a new one took the next free number. Several Claude sessions
now work on the repo at once, each on its own branch, and each saw the same last number on
main. Two records took 0093 on main (the dashboard's and the Houdini graph's), and on 4
December five open pull requests held 0094, 0095 twice, 0096 and 0097. Git doesn't stop
this: the files have different names, and the index row conflicts at most, which was settled
once by calling one of them 0093.1. The test then failed on main after the merge.

## Decision

A new record takes the number of the pull request that adds it, as four digits or more:
`0207-...md` comes from pull request 207. The session opens its pull request first, a draft
if need be, and then names the record. Records 0001-0093 keep their numbers. The Houdini
graph's record takes 0198, its pull request's.

`tests/test_docs.py` checks what it can without asking GitHub: 0001-0093 stay in turn,
no record is numbered 0094-0197 (the next free number a session would reach for), and no
number is used twice. The index lists records in number order.

Numbering a record when its pull request merges was considered. It needs a step that
writes to main after the merge and rewrites every reference, which nothing here may do.
Requiring branches to be up to date before merging was considered too. It catches the clash
before the merge, but every merge then makes each open pull request update and run CI again.

## Consequences

- Numbers have gaps. A record's number still says roughly when it was made, and leads to the
  pull request that discussed it.
- A session that adds a record opens its pull request before it writes the record.
- Open pull requests that took 0094-0097 fail the test until they rename their record to
  their own number.
