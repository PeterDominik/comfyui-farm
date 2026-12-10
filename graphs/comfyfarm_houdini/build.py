"""Writes comfyfarm_houdini.json, the graph (decision 0198), in the shape rdo_graph_core reads
(comfyfarm_trigger's, as Peter's copy of it shows): one Data node per graph parameter, merged
into one input for the PythonProcess that runs resources/comfyfarm_houdini.py.

    python graphs/comfyfarm_houdini/build.py          # rewrite the json, and the resolver's copy
    python graphs/comfyfarm_houdini/build.py --check  # exit 1 when either isn't what this writes

The script's publish lookup is the farm's comfyfarm/publish/resolver.py, copied into resources/ as
comfyfarm_resolver.py (decision 0292): the folder must stand alone in the bank, so the copy goes with it.

A Data node's default decides how dispatchGraph casts the parameter: "REQUIRED" must be given,
a bool is a flag, a dict takes a dict literal. project and entity are filled by dispatchGraph
from the node's context (the ROP's), never given on the command line.
"""

import json
import sys
from pathlib import Path

NAME = "comfyfarm_houdini"
HERE = Path(__file__).resolve().parent
RESOLVER = HERE.parent.parent / "comfyfarm" / "publish" / "resolver.py"
COPY = HERE / "resources" / "comfyfarm_resolver.py"
COPIED = ("# A copy of comfyfarm/publish/resolver.py, written by graphs/comfyfarm_houdini/build.py (decision 0292).\n"
          "# Edit that file and run build.py: never this one.\n")
DESCRIPTION = ("Queue an AI Farm job for frames a Houdini ROP network made, after its Tractor jobs "
               "(Houdini's AI Farm dispatch node). Options: --workflow <name> --input <frames, "
               "latest:<frames> or publish: project=.. asset=.. type=.. name=.. version=..> "
               "[--inputParam <param, or none>] [--params \"{...}\"] [--publish [--publishParams \"{...}\"]] "
               "[--dryRun]. "
               "A publish is looked up with the pipeline when the job starts. "
               "Show and shot for a publish come from the node's context.")
PARAMETERS = [("workflow", "REQUIRED"), ("input", "REQUIRED"), ("params", {}), ("dryRun", False),
              ("publish", False), ("publishParams", {}), ("project", ""), ("entity", ""),
              ("inputParam", "input")]


def graph() -> dict:
    ids = iter(range(2, 1000))          # 1 is the graph's own, as in comfyfarm_trigger's
    node = "rodeofx.com:rdo_graph_core/Node"
    params, data_nodes = {}, []
    for i, (name, default) in enumerate(PARAMETERS, 1):
        tuple_id, node_id = next(ids), next(ids)
        data = {"_id": node_id, "_type": node, "classDefinition": "Data", "inputParameters": {}, "label": name,
                "name": f"Data{i}", "parameters": {"name": name, "value": default}}
        params[name] = [{"_id": tuple_id, "_type": "rodeofx.com:python_built_in/tuple", "_value": [data, "value"]}]
        data_nodes.append(node_id)
    top = [{"_id": n, "_type": node} for n in data_nodes]
    merged = data_nodes[0]
    for i, (name, _) in enumerate(PARAMETERS[1:], 1):
        merge_id = next(ids)
        label = f"{PARAMETERS[0][0]} + {name}" if i == 1 else f"+ {name}"
        top.append({"_id": merge_id, "_type": node, "classDefinition": "Merge",
                    "inputParameters": {"data1": {"_id": merged, "_type": node},
                                        "data2": {"_id": data_nodes[i], "_type": node}},
                    "label": label, "name": f"Merge{i}", "parameters": {"name1": "", "name2": ""}})
        merged = merge_id
    script_id = next(ids)
    top.append({"_id": script_id, "_type": node, "classDefinition": "ResourceFile", "inputParameters": {},
                "label": "Script", "name": "ResourceFile1",
                "parameters": {"exists": True, "filePath": f"resources/{NAME}.py"}})
    top.append({"_id": next(ids), "_type": node, "classDefinition": "PythonProcess",
                "inputParameters": {"processInput": {"_id": merged, "_type": node},
                                    "processScript": {"_id": script_id, "_type": node}},
                "label": "Queue AI Farm job", "name": "PythonProcess1",
                "parameters": {"clusterable": False, "processArguments": None, "pythonRequires": None,
                               "rezPackages": None}})
    return {"_id": 1, "_type": "rodeofx.com:rdo_graph_core/Graph", "description": DESCRIPTION,
            "name": NAME, "parameters": params, "topLevelNodes": top}


def text() -> str:
    return json.dumps(graph(), indent=1, sort_keys=True) + "\n"


def resolver() -> str:
    """The resolver's copy, as it goes in resources/."""
    return COPIED + RESOLVER.read_text(encoding="utf-8")


def main(argv) -> int:
    written = {HERE / f"{NAME}.json": text(), COPY: resolver()}
    if "--check" in argv:
        stale = 0
        for path, content in written.items():
            same = path.exists() and path.read_text(encoding="utf-8") == content
            print(f"{path}: {'as built' if same else 'differs from build.py: run it'}")
            stale += not same
        return 1 if stale else 0
    for path, content in written.items():
        path.write_text(content, encoding="utf-8")
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
