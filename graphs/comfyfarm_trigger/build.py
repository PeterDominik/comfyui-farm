"""Writes comfyfarm_trigger.json, Daiquiri's graph, in the shape rdo_graph_core reads: one Data node per graph
parameter, merged into one input for the PythonProcess that runs resources/comfyfarm_trigger.py.

    python graphs/comfyfarm_trigger/build.py          # rewrite the json beside this file
    python graphs/comfyfarm_trigger/build.py --check  # exit 1 when the json isn't what this writes

This folder is the graph's source: a change is made here, built, tested, and the folder is then copied to the
bank (/rdo/bank/comfy_farm/graphs/comfyfarm_trigger/), which is what Daiquiri runs; nothing is edited in the
bank (docs/rodeo-graphs-llm-guide.md, "Deploying"). The first version was written in the bank, with rdo_graph_core's
own editor API; this file writes that graph byte for byte (checked on 6 December), without needing a studio
environment, as comfyfarm_houdini's build.py does.

A Data node's default decides how dispatchGraph casts the parameter: "REQUIRED" must be given, a bool is a flag, a
dict takes a dict literal, a string is a string. Daiquiri passes versionId and description itself, from the event,
and `workflow` and the rest come from the entity's sg_options.
"""

import json
import sys
from pathlib import Path

NAME = "comfyfarm_trigger"
HERE = Path(__file__).resolve().parent
DESCRIPTION = ("Queue a comfy-farm job for a ShotGrid Version (Daiquiri -> comfy-farm). Daiquiri entity: "
               "sg_process = this graph, sg_options = --workflow <name> [--publish] [--publishParams \"{...}\"] "
               "[--params \"{...}\"] [--dryRun]. The Version id comes from Daiquiri's --versionId and the daily's "
               "description from its --description.")
# In the order the Data nodes were made, which is their number (Data1 ...) and the order they are merged in.
PARAMETERS = [("versionId", "REQUIRED"), ("workflow", "REQUIRED"), ("params", {}), ("dryRun", False),
              ("publish", False), ("publishParams", {}), ("description", "")]


def graph() -> dict:
    node = "rodeofx.com:rdo_graph_core/Node"
    # The ids of the first nodes follow the parameters' names, in alphabetical order (as rdo_graph_core wrote the
    # file): a tuple, then its Data node, for each. The merges, the script and the process come after.
    ids = iter(range(2, 1000))
    params, data_ids = {}, {}
    numbers = {name: i for i, (name, _) in enumerate(PARAMETERS, 1)}
    for name in sorted(numbers):
        default = dict(PARAMETERS)[name]
        tuple_id, node_id = next(ids), next(ids)
        data = {"_id": node_id, "_type": node, "classDefinition": "Data", "inputParameters": {}, "label": name,
                "name": f"Data{numbers[name]}", "parameters": {"name": name, "value": default}}
        params[name] = [{"_id": tuple_id, "_type": "rodeofx.com:python_built_in/tuple", "_value": [data, "value"]}]
        data_ids[name] = node_id
    top = [{"_id": data_ids[name], "_type": node} for name, _ in PARAMETERS]
    merged = data_ids[PARAMETERS[0][0]]
    for i, (name, _) in enumerate(PARAMETERS[1:], 1):
        merge_id = next(ids)
        label = f"{PARAMETERS[0][0]} + {name}" if i == 1 else f"+ {name}"
        top.append({"_id": merge_id, "_type": node, "classDefinition": "Merge",
                    "inputParameters": {"data1": {"_id": merged, "_type": node},
                                        "data2": {"_id": data_ids[name], "_type": node}},
                    "label": label, "name": f"Merge{i}", "parameters": {"name1": "", "name2": ""}})
        merged = merge_id
    script_id = next(ids)
    top.append({"_id": script_id, "_type": node, "classDefinition": "ResourceFile", "inputParameters": {},
                "label": "Script", "name": "ResourceFile1",
                "parameters": {"exists": True, "filePath": f"resources/{NAME}.py"}})
    top.append({"_id": next(ids), "_type": node, "classDefinition": "PythonProcess",
                "inputParameters": {"processInput": {"_id": merged, "_type": node},
                                    "processScript": {"_id": script_id, "_type": node}},
                "label": "Queue comfy-farm job", "name": "PythonProcess1",
                "parameters": {"clusterable": False, "processArguments": None, "pythonRequires": None,
                               "rezPackages": None}})
    return {"_id": 1, "_type": "rodeofx.com:rdo_graph_core/Graph", "description": DESCRIPTION,
            "name": NAME, "parameters": params, "topLevelNodes": top}


def text() -> str:
    # No newline at the end: that is how the file in the bank folder ends.
    return json.dumps(graph(), indent=2, sort_keys=True)


def main(argv) -> int:
    path = HERE / f"{NAME}.json"
    if "--check" in argv:
        same = path.exists() and path.read_text(encoding="utf-8") == text()
        print(f"{path}: {'as built' if same else 'differs from build.py: run it'}")
        return 0 if same else 1
    path.write_text(text(), encoding="utf-8")
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
