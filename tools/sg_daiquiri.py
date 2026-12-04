"""Writes the farm's Daiquiri Automates to ShotGrid (README: Automates; decision 0085): publishes
one the dashboard built, puts one on hold or back to Approved, or deletes one.

The manager runs it, as it runs tools/sg_ami.py for the right-click menu: in a clean login
shell, in the pipeline's rez environment, so it has rdo_publish_pipeline's ShotGrid client
(the manager's own script is read only). The manager writes what to do to a JSON file first:

    {"action": "publish", "graph": "<the farm's graph>", "show": "bri3", "owner": "jdoe",
     "status": "apr", "id": null, "fields": {code, description, sg_process, sg_options, ...}}
    {"action": "status", "graph": ..., "id": 123, "status": "hld"}
    {"action": "delete", "graph": ..., "id": 123}

    python tools/sg_daiquiri.py --pipeline --request <file> [--apply]

It only touches Daiquiri Automates (CustomEntity23) whose process is the farm's graph, and
checks again what the manager checked: the options and the text Daiquiri puts in a shell,
the project, the status (one the site has), the name (one per show). It changes ShotGrid,
so without --apply it only says what it would do. Its last line is `RESULT: <json>` for the
manager: {ok, action, id, why}.

Standalone (standard library only, Python 3.7+), next to sg_ami.py, whose pipeline client it
uses."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sg_ami import PIPELINE, Stop, pipeline_client   # noqa: E402

ENTITY = "CustomEntity23"
# What a shell reads (decision 0084): never in the name or the description, which Daiquiri
# puts in a double-quoted notice. The options hold quotes and braces the farm wrote, so only
# what would end or run a command is refused there, then they must split as written.
FORBIDDEN = "\"'$`\\;|&<>{}"
FORBIDDEN_IN_OPTIONS = "$`\\;|&<>\n\r"
_GRAPH = re.compile(r"^/[A-Za-z0-9_./-]+$")
_SHOW = re.compile(r"^[A-Za-z0-9_]+$")
_STATUS = re.compile(r"^[A-Za-z0-9_]{1,16}$")
NEEDED = ("code", "project", "sg_process", "sg_options", "sg_status_list", "sg_trigger_status", "sg_trigger_steps",
          "sg_publish_type", "sg_trigger_context")
WRITTEN = ("code", "description", "sg_process", "sg_options", "sg_trigger_status", "sg_trigger_steps",
           "sg_publish_type", "sg_trigger_context", "sg_context_type", "sg_publishflow_tokens")
ACTIONS = ("publish", "status", "delete")


def parse_args(argv):
    p = argparse.ArgumentParser(prog="sg_daiquiri.py", description=__doc__.split("\n\n")[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--request", required=True, metavar="FILE", help="what to do, as the manager wrote it (JSON)")
    p.add_argument("--apply", action="store_true", help="do it (without: only say what it would do)")
    p.add_argument("--pipeline", action="store_true", help=f"use the pipeline's ShotGrid client ({PIPELINE})")
    p.add_argument("--pipeline-path", action="append", default=[], metavar="FOLDER",
                   help=f"import {PIPELINE} from this folder (implies --pipeline)")
    args = p.parse_args(argv)
    args.pipeline = args.pipeline or bool(args.pipeline_path)
    if not args.pipeline:
        p.error("give --pipeline: it writes with the pipeline's ShotGrid client")
    return args


def read_request(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            req = json.load(f)
    except (OSError, ValueError) as e:
        raise Stop(f"The request in {path} can't be read: {e}") from None
    if not isinstance(req, dict) or req.get("action") not in ACTIONS:
        raise Stop(f"{path} isn't a request from the farm (action: {', '.join(ACTIONS)}).")
    if not _GRAPH.match(str(req.get("graph") or "")):
        raise Stop(f"{path} has no graph, or one that isn't a plain path: {req.get('graph')!r}.")
    return req


def check_text(value, what: str) -> None:
    text = "" if value is None else value
    if not isinstance(text, str):
        raise Stop(f"{what} isn't text.")
    bad = sorted({c for c in text if c in FORBIDDEN or not " " <= c <= "~"})
    if bad:
        raise Stop(f"{what} has {' '.join(repr(c) for c in bad)}, which can't go into what Daiquiri runs.")


def check_options(options) -> None:
    if not isinstance(options, str) or not options.startswith("--workflow "):
        raise Stop("The options aren't the farm's (they start with --workflow).")
    if any(c in options for c in FORBIDDEN_IN_OPTIONS) or any(not " " <= c <= "~" for c in options):
        raise Stop("The options hold something a shell would read as a command: not written.")
    try:
        words = shlex.split(options)
    except ValueError as e:
        raise Stop(f"The options don't split as a shell would read them ({e}): not written.") from None
    if len(words) < 2 or words[0] != "--workflow":
        raise Stop("The options aren't the farm's (they start with --workflow <name>).")


def valid_statuses(schema: dict) -> list:
    props = (schema.get("sg_status_list") or {}).get("properties") or {}
    return list((props.get("valid_values") or {}).get("value") or [])


def check_status(status, schema: dict) -> str:
    status = str(status or "")
    if not _STATUS.match(status):
        raise Stop(f"{status!r} isn't a status.")
    have = valid_statuses(schema)
    if have and status not in have:
        raise Stop(f"{ENTITY}'s status can't be {status} on this site: it takes {', '.join(have)}.")
    return status


def farm_entity(sg, eid, graph: str) -> dict:
    """The Automate `eid`, if it is one of the farm's (its process is the farm's graph)."""
    try:
        eid = int(eid)
    except (TypeError, ValueError):
        raise Stop(f"{eid!r} isn't a {ENTITY} id.") from None
    row = sg.find_one(ENTITY, [["id", "is", eid]], ["code", "sg_process", "sg_status_list", "project"])
    if not row:
        raise Stop(f"There is no {ENTITY} {eid} (deleted already?).")
    if row.get("sg_process") != graph:
        raise Stop(f"{ENTITY} {eid} ({row.get('code')}) doesn't run the farm's graph: the farm leaves it alone.")
    return row


def owner_value(sg, schema: dict, login: str):
    """sg_job_owner as the site holds it: a HumanUser (by login), or the login as text; None
    when the site has no such field or no such user."""
    field = schema.get("sg_job_owner")
    if not field or not login:
        return None
    kind = (field.get("data_type") or {}).get("value")
    if kind in ("entity", "multi_entity"):
        user = sg.find_one("HumanUser", [["login", "is", login]], ["login", "name"])
        if not user:
            return None
        link = {"type": "HumanUser", "id": user["id"]}
        return [link] if kind == "multi_entity" else link
    return login


def as_written(fields: dict) -> dict:
    out = {}
    for k, v in fields.items():
        if isinstance(v, list):
            out[k] = [{"type": r["type"], "id": int(r["id"])} for r in v]
        elif isinstance(v, dict):
            out[k] = {"type": v["type"], "id": int(v["id"])}
        else:
            out[k] = v
    return out


def publish(sg, req: dict, schema: dict, apply: bool, say) -> dict:
    graph, fields = req["graph"], dict(req.get("fields") or {})
    show = str(req.get("show") or "")
    if not _SHOW.match(show):
        raise Stop(f"{show!r} isn't a show.")
    if fields.get("sg_process") != graph:
        raise Stop("The Automate's process isn't the farm's graph: not written.")
    check_options(fields.get("sg_options"))
    check_text(fields.get("code"), "The name")
    check_text(fields.get("description"), "The description")
    if not str(fields.get("code") or "").strip():
        raise Stop("The Automate has no name.")
    for k in ("sg_trigger_status", "sg_publish_type", "sg_trigger_context", "sg_context_type", "sg_publishflow_tokens"):
        v = fields.get(k)
        if k == "sg_trigger_context" and isinstance(v, str):
            # A picked shot ends with $, its end (decision 0096): only there, at the end of a
            # pattern, where no shell reads it.
            v = " ".join(w[:-1] if w.endswith("$") else w for w in v.split(" "))
        if v is not None and (not isinstance(v, str) or any(c in v for c in "\"'$`;|&<>\n\r")):
            raise Stop(f"{k} has something Daiquiri's shell or its filters can't take: not written.")
    steps = fields.get("sg_trigger_steps") or []
    if not (isinstance(steps, list) and steps and all(isinstance(s, dict) and s.get("type") == "Step" for s in steps)):
        raise Stop("The Automate fires on no step.")
    status = check_status(req.get("status"), schema)
    project = sg.find_one("Project", [["tank_name", "is", show]], ["name", "tank_name"])
    if not project:
        raise Stop(f"No ShotGrid project has tank_name {show}.")
    want = {k: fields[k] for k in WRITTEN if k in fields and k in schema}
    want["project"] = {"type": "Project", "id": project["id"]}
    owner = owner_value(sg, schema, str(req.get("owner") or ""))
    if owner is not None:
        want["sg_job_owner"] = owner
    elif "sg_job_owner" in schema and req.get("owner"):
        say(f"No ShotGrid user has the login {req['owner']}: the Automate is written without a job owner.")
    same_name = sg.find(ENTITY, [["project", "is", want["project"]], ["code", "is", want["code"]]],
                        ["code", "sg_process"]) or []
    eid = req.get("id")
    if eid:
        row = farm_entity(sg, eid, graph)
        if (row.get("project") or {}).get("id") != project["id"]:
            raise Stop(f"{row.get('code')} is on another show: an Automate stays on its show (copy it instead).")
        if any(r["id"] != row["id"] for r in same_name):
            raise Stop(f"{show} already has an Automate named {want['code']}: pick another name.")
        say(f"{'Changing' if apply else 'Would change'} {ENTITY} {row['id']} ({row.get('code')}) on {show}, "
            f"status {status}")
        if apply:
            sg.update(ENTITY, row["id"], as_written({**want, "sg_status_list": status}))
        return {"action": "changed", "id": row["id"]}
    if same_name:
        raise Stop(f"{show} already has an Automate named {want['code']} ({ENTITY} {same_name[0]['id']}): "
                   "pick another name.")
    say(f"{'Creating' if apply else 'Would create'} {ENTITY} {want['code']!r} on {show}, status {status}: "
        f"{want.get('sg_options')}")
    if not apply:
        return {"action": "would create", "id": None}
    made = sg.create(ENTITY, as_written({**want, "sg_status_list": status}))
    say(f"Made {ENTITY} {made['id']}.")
    return {"action": "created", "id": made["id"]}


def run(args, sg, req: dict, out) -> dict:
    say = lambda *a: print(*a, file=out)      # noqa: E731
    try:
        schema = sg.schema_field_read(ENTITY)
    except Exception as e:  # noqa: BLE001 - say what ShotGrid said
        raise Stop(f"ShotGrid wouldn't show the {ENTITY} fields to this client: {type(e).__name__}: {e}") from None
    missing = [f for f in NEEDED if f not in schema]
    if missing:
        raise Stop(f"This site's {ENTITY} has no {', '.join(missing)}: it isn't Daiquiri's Automate here.")
    if req["action"] == "publish":
        return publish(sg, req, schema, args.apply, say)
    row = farm_entity(sg, req.get("id"), req["graph"])
    if req["action"] == "status":
        status = check_status(req.get("status"), schema)
        say(f"{'Setting' if args.apply else 'Would set'} {ENTITY} {row['id']} ({row.get('code')}) to {status} "
            f"(it was {row.get('sg_status_list')})")
        if args.apply:
            sg.update(ENTITY, row["id"], {"sg_status_list": status})
        return {"action": "status", "id": row["id"], "status": status}
    say(f"{'Deleting' if args.apply else 'Would delete'} {ENTITY} {row['id']} ({row.get('code')}): ShotGrid keeps it "
        "in its trash")
    if args.apply:
        sg.delete(ENTITY, row["id"])
    return {"action": "deleted", "id": row["id"]}


def main(argv=None, pipeline=pipeline_client, out=None) -> int:
    """The command line. 0 when done, 1 when not; the last line is RESULT: <json> either way."""
    out = out or sys.stdout
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        req = read_request(args.request)
        sg = pipeline(args.pipeline_path)
        result = {"ok": True, "applied": args.apply, **run(args, sg, req, out)}
        code = 0
    except Stop as e:
        print(str(e), file=out)
        result, code = {"ok": False, "why": str(e)}, 1
    except Exception as e:  # noqa: BLE001 - ShotGrid's own errors
        why = f"ShotGrid said: {type(e).__name__}: {e}"
        print(why, file=out)
        result, code = {"ok": False, "why": why}, 1
    print("RESULT: " + json.dumps(result), file=out)
    return code


if __name__ == "__main__":
    sys.exit(main())
