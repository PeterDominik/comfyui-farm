"""The workfile that recreates a job (decisions 0310 and 0311): a small Nuke script the farm writes as text, which
the publish graph publishes as a `workfile` and links to the job's published pictures.

It holds a Read for each picture the job read, a Read of the result as the farm wrote it, and one node that carries
the job's record: the workflow, every parameter and every input as the job had them. The record is what the farm's
Nuke client needs to build the real AI Farm node again; here it is a plain node, so the script opens in a Nuke that
has no client, and the node its client builds is always the one the artist's client knows.

The record is base64 of its JSON: a .nk is Tcl, where a prompt's brackets, braces and dollars would otherwise be
run as code. The node's label says the same in words, escaped as nuke.nk_value escapes any knob.

Written by the manager, not by the graph: it has the job. No Nuke runs for it.

The same record goes into each picture the job writes, where the farm is asked to (provenance.pictures, decision
0331): the text the node's knob holds, in a PNG's text chunk or an EXR's header (fileio/stamp.py has its name). A
published picture is a copy of the farm's, byte for byte, so it carries it too, and the client builds the node from
a Read of either."""

from __future__ import annotations

import base64
import json
import re

from .nuke import FILE_TYPES, nk_value

__all__ = ["FORMAT", "RECORD_KNOB", "NODE", "PICTURE_MAX", "nuke_script", "record_of", "record_text",
           "read_record", "file_name"]

FORMAT = 1                       # the record's format (comfyfarm_workfile): a reader checks it
RECORD_KNOB = "cf_record"        # base64 of the record's JSON, on the record's node
NODE = "AIFarm_job_"             # the record's node is NODE + the job's first eight characters
PICTURE_MAX = 64000              # a record longer than this as text stays out of the pictures: every frame holds it
_NAME = re.compile(r"[^A-Za-z0-9_]")
_SPACING = 140                   # between nodes in the node graph


def record_of(job: dict, wf, farm_url: str = "") -> dict:
    """What recreates a job, from the job as the manager keeps it: the workflow, the parameters as submitted, each
    input as the job read it (a path, and the publish a placeholder named), and where the full record is (the
    agent's provenance file, decision 0038)."""
    info = job.get("info") or {}
    outputs = job.get("outputs") or {}
    return {"comfyfarm_workfile": FORMAT, "job": job["id"], "name": job.get("name"), "user": job.get("user"),
            "workflow": wf.name, "workflow_label": wf.label,
            "fingerprint": (job.get("request") or {}).get("definition"),
            "show": info.get("show"), "shot": info.get("shot"), "finished_at": job.get("finished_at"),
            "params": job.get("params") or {}, "published_inputs": info.get("published_inputs") or {},
            "provenance": outputs.get("provenance_posix") or outputs.get("provenance"), "farm": farm_url or None}


def record_text(record: dict) -> str:
    """A record as its node's knob and a picture hold it: base64 of its JSON, so nothing in a prompt is read as
    Tcl in a script, and a picture's text stays plain ASCII."""
    return base64.b64encode(json.dumps(record, sort_keys=True).encode("utf-8")).decode("ascii")


def file_name(job: dict, wf) -> str:
    """The script's name before it is published (the pipeline renames a publish's one file to the publish's)."""
    return f"aifarm_{_NAME.sub('_', wf.name)}_{job['id'][:8]}.nk"


def _read(name: str, path: str, first, last, label: str, x: int, movie: bool = False) -> list[str]:
    lines = ["Read {", " inputs 0", f" file {nk_value(path)}"]
    ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
    if ext in FILE_TYPES:
        lines.append(f" file_type {FILE_TYPES[ext]}")
    if first is not None and not movie:
        last = first if last is None else last
        lines += [f" first {int(first)}", f" last {int(last)}", f" origfirst {int(first)}", f" origlast {int(last)}",
                  " origset true"]
    return lines + [f" name {nk_value(_NAME.sub('_', name))}", f" label {nk_value(label)}", f" xpos {x}", " ypos 0",
                    "}"]


def nuke_script(record: dict, *, inputs: dict[str, dict | None], output: dict | None = None) -> str:
    """The script's text. `inputs`: {param: {path, first, last, kind} or None}, the pictures the job read, at
    studio paths; `output`: {path, first, last}, the result as the farm wrote it."""
    job = str(record.get("job") or "")
    first = (output or {}).get("first")
    last = (output or {}).get("last")
    lines = ["# AI Farm job %s: the script that recreates it. The node %s%s carries the job's record."
             % (job[:8], NODE, job[:8]),
             "Root {", " inputs 0"]
    if first is not None:
        lines += [f" first_frame {int(first)}", f" last_frame {int(first if last is None else last)}",
                  " lock_range true"]
    lines.append("}")
    x = 0
    for param in sorted(inputs):
        src = inputs[param]
        if not src or not src.get("path"):
            continue
        lines += _read(f"AIFarm_input_{param}", str(src["path"]), src.get("first"), src.get("last"),
                       f"AI Farm {job[:8]}\ninput {param}, as the job read it", x, movie=src.get("kind") == "movie")
        x += _SPACING
    if output and output.get("path"):
        lines += _read("AIFarm_result", str(output["path"]), first, last,
                       f"AI Farm {job[:8]}\nthe result, the farm's own copy", x)
        x += _SPACING
    encoded = record_text(record)
    label = "\n".join(filter(None, [
        f"AI Farm job {job[:8]}", str(record.get("workflow_label") or record.get("workflow") or ""),
        f"by {record['user']}" if record.get("user") else "",
        "Open with the AI Farm client to build its node again."]))
    lines += ["NoOp {", " inputs 0", f" name {NODE}{_NAME.sub('_', job[:8])}", f" label {nk_value(label)}",
              ' addUserKnob {20 cf_tab l "AI Farm"}',
              " addUserKnob {1 cf_job l job}", f" cf_job {nk_value(job)}",
              " addUserKnob {1 cf_workflow l workflow}", f" cf_workflow {nk_value(record.get('workflow') or '')}",
              f" addUserKnob {{1 {RECORD_KNOB} l record}}", f" {RECORD_KNOB} {encoded}",
              f" xpos {x}", " ypos 0", "}"]
    return "\n".join(lines) + "\n"


def read_record(text: str) -> dict | None:
    """The record a script carries, or None: what the farm's Nuke client reads when the script is opened."""
    m = re.search(rf"^ {RECORD_KNOB} ([A-Za-z0-9+/=]+)\s*$", text or "", re.MULTILINE)
    if not m:
        return None
    try:
        record = json.loads(base64.b64decode(m.group(1)).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    return record if isinstance(record, dict) and record.get("comfyfarm_workfile") == FORMAT else None
