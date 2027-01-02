"""Logs a machine can read: one JSON object per line, next to the text log people read.

The text log stays as it is. With `log_json: true` the same lines also go to a `.jsonl`
file, each with the fields a log collector filters on: when, level, which process on which
machine, and the job and worker the line is about. Standard library only.

Also the end of a log as a person reads it (`tail`): what an agent sends when the Machines tab
asks for its log, or its ComfyUI's (decision 0369).
"""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import time

# Every log call in the farm names its job as "job 1a2b3c4d" (or set, or cancel) and its
# machine as "agent NAME" or "worker NAME". Reading them back out of the message keeps the
# call sites as they are; a call can also pass them itself: log.info(..., extra={"job": id}).
_JOB = re.compile(r"\b(?:job|set|cancel) ([0-9a-f]{8})\b")
_WORKER = re.compile(r"\b(?:agent|worker) ([\w.-]*\w)")


class JsonFormatter(logging.Formatter):
    def __init__(self, **fixed: str):
        """`fixed` goes on every line: role (manager or agent), host, the agent's name."""
        super().__init__()
        self.fixed = {k: v for k, v in fixed.items() if v}

    def format(self, record: logging.LogRecord) -> str:
        msg = record.getMessage()
        line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
                "level": record.levelname.lower(), "logger": record.name, **self.fixed, "msg": msg}
        job = getattr(record, "job", None) or (m.group(1) if (m := _JOB.search(msg)) else None)
        worker = getattr(record, "worker", None) or (m.group(1) if (m := _WORKER.search(msg)) else None)
        if job:
            line["job"] = str(job)[:8]
        if worker:
            line["worker"] = worker
        if record.exc_info:
            line["error"] = self.formatException(record.exc_info)
        return json.dumps(line, ensure_ascii=False, default=str)


def json_handler(path, role: str, agent: str | None = None) -> logging.Handler:
    """A rotating .jsonl file, sized like the text log."""
    import logging.handlers
    h = logging.handlers.RotatingFileHandler(path, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
    h.setFormatter(JsonFormatter(role=role, host=socket.gethostname(), agent=agent))
    return h


def text_log() -> str | None:
    """The text log this process writes (cli.setup_logging's rotating file); None: it writes none."""
    for h in logging.getLogger().handlers:
        if isinstance(h, logging.FileHandler) and not isinstance(h.formatter, JsonFormatter):
            return h.baseFilename
    return None


TAIL_BYTES = 512_000        # the most of a file's end that is read for its last lines
LINE_CHARS = 2000           # a longer line is cut: one line must not fill the page
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")      # colours and cursor moves a terminal would act on


def tail(path, lines: int, max_bytes: int = TAIL_BYTES) -> dict:
    """The last `lines` lines of a text file, as a terminal would show them: {lines, more, size}.
    `more`: the file holds lines before these. Only the last max_bytes are read, so a large
    log costs the same as a small one. A progress bar redrawn in place (ComfyUI's, with carriage
    returns) is one line, its last state. Bytes that aren't UTF-8 are replaced, not refused: the
    file is another program's output. OSError when the file can't be read."""
    with open(path, "rb") as f:
        size = f.seek(0, os.SEEK_END)
        start = max(0, size - max_bytes)
        f.seek(start)
        rows = f.read().decode("utf-8", errors="replace").split("\n")
    if start:
        rows = rows[1:]                 # cut somewhere in its middle
    if rows and not rows[-1]:
        rows.pop()                      # the file ends with a newline
    out = []
    for row in rows:
        row = _ANSI.sub("", row.rstrip("\r")).rsplit("\r", 1)[-1]
        out.append(row if len(row) <= LINE_CHARS else row[:LINE_CHARS] + " ...")
    lines = max(1, int(lines))
    return {"lines": out[-lines:], "more": bool(start) or len(out) > lines, "size": size}
