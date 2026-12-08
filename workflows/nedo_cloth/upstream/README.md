# NeDO's own files

These are files of NeDO, the Neural Deformable Optimizer (Jingyu Zhou, Chenyang Zhou, Junjie
Cao, Miles Macklin, Anka He Chen), copied unchanged from

    https://github.com/zhojyu/nedo
    commit d8584335350e9171096d852378e55f47f60b82b8 (6 December 2026)

under its Apache License 2.0 (`LICENSE` here):

| File | What |
|---|---|
| `infer.py` | NeDO's entry point: one scene in, one rollout out. The process runs it as it is |
| `examples/scenes.py`, `examples/__init__.py` | the module `infer.py` imports for its own generated example scenes; the farm's jobs use none of them |
| `config.yaml` | NeDO's default settings, which a job's plan is laid over |
| `LICENSE` | the Apache License 2.0 |

They are here because NeDO's Python package holds the solver and not its entry point. The
solver itself (`nedo/`) is installed from the same commit by the `nedo` runner environment
(`environments/nedo`). NeDO's checkpoint is not here and not in this repository.

To move to a newer NeDO: change the commit in `environments/nedo/pyproject.toml`, lock it
again, copy these files from that commit, and change the commit in `run.py`, in this file and
the hashes in `tests/test_nedo.py`, which checks all of them against one another.
