"""Writes comfyfarm_publish.json, the farm's publish graph (decisions 0310 and 0311), in the shape rdo_graph_core
reads (as the farm's other graphs): one Data node for the graph's parameter, the farm's id of the publish, wired into
the input of one PythonProcess that runs resources/comfyfarm_publish.py.

    python graphs/comfyfarm_publish/build.py          # rewrite the json
    python graphs/comfyfarm_publish/build.py --check  # exit 1 when it isn't what this writes

One task, not one per output: a job's outputs are published in an order (the workfile first, then what links it), and
the farm lets one task publish, once. The script needs nothing of the farm's code: it asks the farm what to publish
and calls the pipeline's publish manager, so the folder holds no copy of anything.
"""

import json
import sys
from pathlib import Path

NAME = "comfyfarm_publish"
HERE = Path(__file__).resolve().parent
DESCRIPTION = ("Publish a finished AI Farm job's outputs as they are: each one a pipeline publish of its own, "
               "registered in ShotGrid under its publish type, with the Nuke script that recreates the job as its "
               "workfile. The farm's manager dispatches it: --publish <the farm's id of the publish>. Its one task "
               "asks the farm what to publish, checks every file, publishes, and tells the farm what each output "
               "became.")


def graph() -> dict:
    ids = iter(range(2, 1000))          # 1 is the graph's own, as in the farm's other graphs
    node = "rodeofx.com:rdo_graph_core/Node"
    tuple_id, publish_id, script_id = next(ids), next(ids), next(ids)
    publish = {"_id": publish_id, "_type": node, "classDefinition": "Data", "inputParameters": {},
               "label": "publish", "name": "Data1", "parameters": {"name": "publish", "value": "REQUIRED"}}
    params = {"publish": [{"_id": tuple_id, "_type": "rodeofx.com:python_built_in/tuple",
                           "_value": [publish, "value"]}]}
    top = [{"_id": publish_id, "_type": node},
           {"_id": script_id, "_type": node, "classDefinition": "ResourceFile", "inputParameters": {},
            "label": "Script", "name": "ResourceFile1",
            "parameters": {"exists": True, "filePath": f"resources/{NAME}.py"}},
           {"_id": next(ids), "_type": node, "classDefinition": "PythonProcess",
            "inputParameters": {"processInput": {"_id": publish_id, "_type": node},
                                "processScript": {"_id": script_id, "_type": node}},
            "label": "Publish the job's outputs", "name": "PythonProcess1",
            "parameters": {"clusterable": False, "processArguments": None, "pythonRequires": None,
                           "rezPackages": None}}]
    return {"_id": 1, "_type": "rodeofx.com:rdo_graph_core/Graph", "description": DESCRIPTION,
            "name": NAME, "parameters": params, "topLevelNodes": top}


def text() -> str:
    return json.dumps(graph(), indent=1, sort_keys=True) + "\n"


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
