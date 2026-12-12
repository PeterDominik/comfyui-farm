"""Writes comfyfarm_prep.json, the prep graph (decision 0305), in the shape rdo_graph_core reads (as
comfyfarm_houdini's): one Data node for the graph's parameter, the farm's job id; then LANES lanes, each a Data node
saying which lane it is, merged with the job into the input of a PythonProcess that runs resources/comfyfarm_prep.py.
The lanes hang on nothing but the job, so dispatchGraph makes each a task of its own, which Tractor gives to a blade
of its own.

    python graphs/comfyfarm_prep/build.py          # rewrite the json, and the copies of the farm's code
    python graphs/comfyfarm_prep/build.py --check  # exit 1 when any isn't what this writes

A lane converts with the farm's own code: comfyfarm/fileio, copied into resources/comfyfarm_fileio/ (the modules the
lane imports, and theirs), so the folder stands alone in the bank, as the resolver's copy does (decision 0292). The
first lane makes an Alembic input one USD with the resolver's flatten (decision 0307): comfyfarm/publish/resolver.py,
copied into resources/comfyfarm_resolver.py as the Houdini graph's is.
"""

import ast
import json
import sys
from pathlib import Path

NAME = "comfyfarm_prep"
LANES = 8                      # blades per job at most; a lane with no frames of its own says so at once
HERE = Path(__file__).resolve().parent
FILEIO = HERE.parent.parent / "comfyfarm" / "fileio"
COPY = HERE / "resources" / "comfyfarm_fileio"
RESOLVER = HERE.parent.parent / "comfyfarm" / "publish" / "resolver.py"
RESOLVER_COPY = HERE / "resources" / "comfyfarm_resolver.py"
RESOLVER_COPIED = ("# A copy of comfyfarm/publish/resolver.py, written by graphs/comfyfarm_prep/build.py "
                   "(decision 0307).\n# Edit that file and run build.py: never this one.\n")
NEEDED = ("__init__", "cache", "convert", "wire")      # what comfyfarm_prep_lane.py imports
COPIED = ("# A copy of comfyfarm/fileio/{name}, written by graphs/comfyfarm_prep/build.py (decision 0305).\n"
          "# Edit that file and run build.py: never this one.\n")
DESCRIPTION = ("Convert an AI Farm job's long EXR inputs into the conversion cache (ai_preprocess/ beside the EXRs) "
               "on Tractor's blades, before a GPU machine takes the job, and make its Alembic inputs one USD with the "
               "pipeline's usdcat. The farm's manager dispatches it: --job <the farm's job id>. Each of its %d "
               "lanes converts its share of the frames and tells the farm; the first makes the USDs." % LANES)


def modules() -> list[str]:
    """The fileio modules the lane needs: NEEDED and what they import of fileio (`from . import x`, `from .x
    import y`), anywhere in the module. `from ..` is only under TYPE_CHECKING in fileio: never run."""
    todo, seen = list(NEEDED), set()
    while todo:
        name = todo.pop()
        if name in seen:
            continue
        seen.add(name)
        tree = ast.parse((FILEIO / f"{name}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 1:
                todo += [node.module.split(".")[0]] if node.module else [a.name for a in node.names]
    return sorted(seen)


def copies() -> dict:
    """{the copy's path: its text} for each module the lane needs."""
    return {COPY / f"{m}.py": COPIED.format(name=f"{m}.py") + (FILEIO / f"{m}.py").read_text(encoding="utf-8")
            for m in modules()}


def resolver() -> str:
    """The resolver's copy, as it goes in resources/ (decision 0307)."""
    return RESOLVER_COPIED + RESOLVER.read_text(encoding="utf-8")


def graph() -> dict:
    ids = iter(range(2, 1000))          # 1 is the graph's own, as in the farm's other graphs
    node = "rodeofx.com:rdo_graph_core/Node"
    tuple_id, job_id = next(ids), next(ids)
    job = {"_id": job_id, "_type": node, "classDefinition": "Data", "inputParameters": {}, "label": "job",
           "name": "Data1", "parameters": {"name": "job", "value": "REQUIRED"}}
    params = {"job": [{"_id": tuple_id, "_type": "rodeofx.com:python_built_in/tuple", "_value": [job, "value"]}]}
    script_id = next(ids)
    top = [{"_id": job_id, "_type": node},
           {"_id": script_id, "_type": node, "classDefinition": "ResourceFile", "inputParameters": {},
            "label": "Script", "name": "ResourceFile1",
            "parameters": {"exists": True, "filePath": f"resources/{NAME}.py"}}]
    for i in range(LANES):
        lane_id, merge_id = next(ids), next(ids)
        top.append({"_id": lane_id, "_type": node, "classDefinition": "Data", "inputParameters": {},
                    "label": f"lane {i + 1} of {LANES}", "name": f"Data{i + 2}",
                    "parameters": {"name": "lane", "value": {"index": i, "of": LANES}}})
        top.append({"_id": merge_id, "_type": node, "classDefinition": "Merge",
                    "inputParameters": {"data1": {"_id": job_id, "_type": node},
                                        "data2": {"_id": lane_id, "_type": node}},
                    "label": f"job + lane {i + 1}", "name": f"Merge{i + 1}", "parameters": {"name1": "", "name2": ""}})
        top.append({"_id": next(ids), "_type": node, "classDefinition": "PythonProcess",
                    "inputParameters": {"processInput": {"_id": merge_id, "_type": node},
                                        "processScript": {"_id": script_id, "_type": node}},
                    "label": f"Convert, lane {i + 1} of {LANES}", "name": f"PythonProcess{i + 1}",
                    "parameters": {"clusterable": False, "processArguments": None, "pythonRequires": None,
                                   "rezPackages": None}})
    return {"_id": 1, "_type": "rodeofx.com:rdo_graph_core/Graph", "description": DESCRIPTION,
            "name": NAME, "parameters": params, "topLevelNodes": top}


def text() -> str:
    return json.dumps(graph(), indent=1, sort_keys=True) + "\n"


def main(argv) -> int:
    written = {HERE / f"{NAME}.json": text(), RESOLVER_COPY: resolver(), **copies()}
    extra = sorted(p for p in COPY.glob("*.py") if p not in written) if COPY.is_dir() else []
    if "--check" in argv:
        stale = 0
        for path, content in written.items():
            same = path.exists() and path.read_text(encoding="utf-8") == content
            print(f"{path}: {'as built' if same else 'differs from build.py: run it'}")
            stale += not same
        for path in extra:
            print(f"{path}: not one build.py writes: run it")
        return 1 if stale or extra else 0
    COPY.mkdir(parents=True, exist_ok=True)
    for path, content in written.items():
        path.write_text(content, encoding="utf-8")
        print(f"wrote {path}")
    for path in extra:                  # a module the lane no longer needs (the repo's folder, never the bank's)
        path.unlink()
        print(f"removed {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
