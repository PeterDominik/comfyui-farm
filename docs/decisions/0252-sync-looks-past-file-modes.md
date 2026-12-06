# 0252. ComfyUI sync looks past file modes

Date: 2026-12-06. Status: accepted.

## Context

Sync refuses to check out a git checkout (ComfyUI or a node pack) that has local changes, unless `--force`
(decision 0033). On tor-flame02-a6000 it refused the move from c67885b to v0.46.4 because git called nearly
every tracked file modified. The files listed are exactly those ComfyUI stores as 100644; the 100755 ones are
not listed. So the machine's copy has every file executable, as a folder copied from a Windows share or a
`chmod -R` leaves it, and git on Linux (core.fileMode on) counts the executable bit as a change. Nothing was
edited, and the only way past was `--force`, which also throws away real edits.

## Decision

- Sync runs its `git status` and `git checkout` with `-c core.fileMode=false`. A change of mode alone is not a
  local change, and the checkout goes ahead without `--force`. Any change to a file's content still is.
- The repository's own config is not changed: what sync ignores is ignored for its own commands only.
- Line endings are not looked past. A file whose line endings changed differs in content as git sees it, and
  telling that apart from an edit is not worth the risk until a machine shows it.

## Consequences

- Files the checkout doesn't touch keep their executable bit, so `git status` outside sync still lists them.
  Running `git config core.fileMode false` in that folder quiets it.
- Not tried on a Windows machine, where git already runs with core.fileMode off.
