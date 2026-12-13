"""Shows, sequences and shots from ShotGrid, for the publish fields' dropdowns.

Connecting: the manager's own read-only API script, SG_SCRIPT_NAME and SG_SCRIPT_KEY
(shotgrid.script_name_env / script_key_env). They're taken from the manager's
environment, or else from shotgrid.env_file (~/.config/comfyfarm/shotgrid.env, KEY=value
lines, readable only by its owner), which the manager reads itself so it works however
it's started (cron, farmctl, by hand). The key is never sent anywhere but ShotGrid.

What's offered:
  shows      Projects matching shotgrid.project_filters (sg_status is Active): the show
             code (shotgrid.show_field, tank_name) and the name
  shots      a show's Shots, leaving out the statuses in shotgrid.hidden_statuses
             (hld omt hdn void): code, sequence, status. The sequences are those of its
             shots; they only narrow the shot list down.

The lists are cached (projects_ttl, shots_ttl) and reloaded on demand (the refresh
buttons, when a shot was just created), at most once per refresh_hold seconds. When
ShotGrid isn't set up or doesn't answer, every call says why and the fields stay free
text: publishing never depends on ShotGrid. A ShotGrid that didn't answer is left alone
for retry_seconds.

check() is what publishing asks before it dispatches: a shot that isn't in the show is
refused (after reloading the show's shots once, in case it's new).

version() is a Version link given as a job's input (comfyfarm.shotgrid.versions): its
frames and movie paths, frame range, and the show, sequence and shot it belongs to,
cached for version_ttl seconds. playlist() is a Playlist's Versions in its order (the
dashboard's Batch Submit), each cached the same way, so checking the rows one by one
doesn't ask ShotGrid again; versions() is several Versions picked in ShotGrid, the same.
Batch Submit's ShotGrid query is comfyfarm.shotgrid.query, on top of these (schema() is
what it asks of a field)."""

from __future__ import annotations

import logging
import os
import re
import stat
import threading
import time
from pathlib import Path

log = logging.getLogger("comfyfarm.shotgrid")

__all__ = ["ShotGrid", "Unavailable", "Refused", "NotFound", "read_env_file"]


class Unavailable(Exception):
    """ShotGrid can't be asked right now (the message says why)."""


class Refused(Unavailable):
    """ShotGrid answered, and refused the request (a field or entity type the site doesn't
    have, a filter it can't take). ShotGrid isn't left alone for it: the next request is
    sent as usual."""


def _refused(e: Exception) -> bool:
    """shotgun_api3 raises Fault when ShotGrid answered with an error; a wrong script or key
    (AuthenticationFault) fails every request, so that one counts as not answering."""
    names = {c.__name__ for c in type(e).__mro__}
    return "Fault" in names and "AuthenticationFault" not in names


class NotFound(Exception):
    """ShotGrid answered: there's no such thing (the message says what)."""


def read_env_file(path) -> dict[str, str]:
    """KEY=value lines (# comments, `export KEY=value` and quotes allowed)."""
    out = {}
    try:
        text = Path(path).expanduser().read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        out[key] = value
    return out


class ShotGrid:
    """The manager's ShotGrid: cached lists, and the publish check. `connect` (tests):
    a function returning a shotgun_api3.Shotgun-like object (find, find_one). `keep`:
    which show codes to offer (the farm: those with a show folder on disk)."""

    def __init__(self, cfg, connect=None, keep=None):
        self.cfg = cfg
        self._connect = connect
        self._keep = keep
        self._sg = None
        self._lock = threading.Lock()           # one ShotGrid call at a time: a connection isn't thread-safe
        self._projects: tuple[float, list[dict]] | None = None
        self._shots: dict[str, tuple[float, list[dict]]] = {}
        self._others: dict[str, tuple[float, dict]] = {}     # show -> its assets and Sequences (entities())
        self._versions: dict[int, tuple[float, dict]] = {}
        self._playlists: dict[int, tuple[float, dict]] = {}
        self._show_codes: dict[int, str] = {}           # project id -> show code, for Versions
        self._schemas: dict[str, tuple[float, dict]] = {}  # entity type -> its fields (schema_field_read)
        self._steps: tuple[float, list[dict]] | None = None   # the pipeline steps (the Automate tab)
        self._published: dict[str, tuple[float, dict]] = {}   # show/kind/entity -> its published files (published())
        self._entity_refs: dict[str, dict] = {}              # show/kind/entity -> its ShotGrid type and id
        self.query_options: dict[str, tuple[float, dict]] = {}   # show -> its query's filters (shotgrid.query)
        self._forced: dict[str, float] = {}
        self._down_until = 0.0
        self._down_why: str | None = None
        self._warned_mode = False

    # ---------------------------------------------------------------- set up?
    def credentials(self) -> tuple[str | None, str | None]:
        name = os.environ.get(self.cfg.script_name_env)
        key = os.environ.get(self.cfg.script_key_env)
        if not (name and key) and self.cfg.env_file:
            path = Path(self.cfg.env_file).expanduser()
            values = read_env_file(path)
            name, key = name or values.get(self.cfg.script_name_env), key or values.get(self.cfg.script_key_env)
            if key and os.name != "nt" and not self._warned_mode:
                try:
                    if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
                        log.warning("%s can be read by others: chmod 600 it (it holds the ShotGrid key)", path)
                except OSError:
                    pass
                self._warned_mode = True
        return name, key

    def why(self) -> str | None:
        """Why ShotGrid isn't used right now, or None when it is."""
        why = self.setup_why()
        if why:
            return why
        if time.time() < self._down_until:
            return self._down_why
        return None

    def setup_why(self) -> str | None:
        """Why ShotGrid isn't set up for the manager (off, no shotgun_api3, no script), or
        None. The dashboard hides the ShotGrid parts then, rather than warn."""
        if not self.cfg.enabled:
            return "ShotGrid lookups are off (shotgrid.enabled in the manager's config.yaml)."
        if self._connect is None:
            try:
                import shotgun_api3  # noqa: F401
            except ImportError:
                return "shotgun_api3 isn't installed in the manager's Python (README: ShotGrid lookups)."
            name, key = self.credentials()
            if not (name and key):
                return (f"The manager has no ShotGrid script: {self.cfg.script_name_env} and "
                        f"{self.cfg.script_key_env} aren't set, in its environment or {self.cfg.env_file}.")
        return None

    def status(self) -> dict:
        why = self.why()
        return {"enabled": why is None, "set_up": self.setup_why() is None, "why": why, "url": self.cfg.url,
                "projects_at": self._projects[0] if self._projects else None,
                "shows_cached": sorted(self._shots)}

    # ---------------------------------------------------------------- asking ShotGrid
    def _conn(self):
        if self._sg is None:
            if self._connect is not None:
                self._sg = self._connect()
            else:
                import shotgun_api3
                name, key = self.credentials()
                self._sg = shotgun_api3.Shotgun(self.cfg.url, script_name=name, api_key=key, connect=False)
                try:
                    self._sg.config.timeout_secs = self.cfg.timeout
                except AttributeError:
                    pass
        return self._sg

    def _ask(self, method: str, *args, **kwargs):
        with self._lock:
            try:
                return getattr(self._conn(), method)(*args, **kwargs)
            except Exception as e:                   # anything: ShotGrid is an aid, never a reason to fail
                msg = " ".join(str(e).split())[:200]
                if _refused(e):
                    log.warning("ShotGrid refused %s: %s", method, msg)
                    raise Refused(f"ShotGrid refused the request ({type(e).__name__}: {msg}).") from None
                self._sg = None
                self._down_why = (f"ShotGrid didn't answer ({type(e).__name__}{': ' + msg if msg else ''}); "
                                  f"trying again in {self.cfg.retry_seconds:.0f} s.")
                self._down_until = time.time() + self.cfg.retry_seconds
                log.warning("ShotGrid %s failed: %s", method, self._down_why)
                raise Unavailable(self._down_why) from None

    def _fresh(self, cached, ttl: float, key: str, refresh: bool) -> bool:
        """Whether a cached list can be used: not too old, and no refresh asked for (a
        refresh is honoured once per refresh_hold seconds)."""
        if cached is None:
            return False
        if refresh and time.time() - self._forced.get(key, 0) >= self.cfg.refresh_hold:
            self._forced[key] = time.time()
            return False
        return time.time() - cached[0] < ttl

    # ---------------------------------------------------------------- the lists
    def projects(self, refresh: bool = False) -> dict:
        """{"projects": [{code, name}], "fetched_at", "why"}: the active shows."""
        why = self.why()
        cached = self._projects
        if why:
            return {"projects": self._public(cached), "fetched_at": cached[0] if cached else None, "why": why,
                    "set_up": self.setup_why() is None}
        if not self._fresh(cached, self.cfg.projects_ttl, "projects", refresh):
            try:
                rows = self._ask("find", "Project", self.cfg.project_filters, ["name", "tank_name", "code"])
            except Unavailable as e:
                return {"projects": self._public(cached), "fetched_at": cached[0] if cached else None, "why": str(e),
                        "set_up": True}
            found = []
            for r in rows or []:
                code = r.get(self.cfg.show_field) or r.get("tank_name") or r.get("code")
                if code and (self._keep is None or self._keep(str(code))):
                    found.append({"code": str(code), "name": str(r.get("name") or code), "id": r.get("id")})
            found.sort(key=lambda p: p["code"].lower())
            cached = self._projects = (time.time(), found)
        return {"projects": self._public(cached), "fetched_at": cached[0], "why": None, "set_up": True}

    @staticmethod
    def _public(cached) -> list[dict]:
        return [{"code": p["code"], "name": p["name"]} for p in (cached[1] if cached else [])]

    def _project(self, show: str, refresh: bool = False) -> dict | None:
        self.projects(refresh)
        want = show.strip().lower()
        return next((p for p in (self._projects[1] if self._projects else []) if p["code"].lower() == want), None)

    def shots(self, show: str, refresh: bool = False) -> dict:
        """{"show", "sequences", "shots": [{code, sequence, status}], "fetched_at", "why"}."""
        out = {"show": show, "sequences": [], "shots": [], "fetched_at": None, "why": None, "known_show": None,
               "set_up": self.setup_why() is None}
        why = self.why()
        key = show.strip().lower()
        cached = self._shots.get(key)
        if why:
            return self._shot_list(out, cached, why)
        if refresh:
            self.projects(refresh=True)      # a new show, too
        project = self._project(show)
        if project is None:
            if self.why():
                return self._shot_list(out, cached, self.why())
            out["known_show"] = False
            out["why"] = f"{show} isn't one of the active shows in ShotGrid."
            return out
        out["show"] = project["code"]
        if not self._fresh(cached, self.cfg.shots_ttl, "shots:" + key, refresh):
            filters = [["project", "is", {"type": "Project", "id": project["id"]}]]
            if self.cfg.hidden_statuses:
                filters.append(["sg_status_list", "not_in", list(self.cfg.hidden_statuses)])
            try:
                rows = self._ask("find", "Shot", filters, ["code", "sg_sequence", "sg_status_list"])
            except Unavailable as e:
                return self._shot_list(out, cached, str(e))
            found = [{"code": str(r["code"]), "sequence": (r.get("sg_sequence") or {}).get("name"),
                      "status": r.get("sg_status_list")} for r in rows or [] if r.get("code")]
            found.sort(key=lambda s: s["code"].lower())
            cached = self._shots[key] = (time.time(), found)
        out["known_show"] = True
        return self._shot_list(out, cached, None)

    @staticmethod
    def _shot_list(out: dict, cached, why: str | None) -> dict:
        shots = cached[1] if cached else []
        out.update(shots=shots, sequences=sorted({s["sequence"] for s in shots if s["sequence"]}, key=str.lower),
                   fetched_at=cached[0] if cached else None, why=why)
        return out

    def entities(self, show: str, refresh: bool = False) -> dict:
        """What a publish can go to in a show: shots() with its assets [{code, type, status}] added, and its
        sequences, from ShotGrid's Sequences as well as from its shots' names. The forms' Publish to field lists
        them (decision 0242). An error reading assets or Sequences keeps the shots, and says why."""
        out = dict(self.shots(show, refresh), assets=[])
        key = show.strip().lower()
        cached = self._others.get(key)
        if out["known_show"] is True and not self._fresh(cached, self.cfg.shots_ttl, "others:" + key, refresh):
            project = self._project(show)
            filters = [["project", "is", {"type": "Project", "id": project["id"]}]]
            if self.cfg.hidden_statuses:
                filters.append(["sg_status_list", "not_in", list(self.cfg.hidden_statuses)])
            try:
                assets = self._ask("find", "Asset", filters, ["code", "sg_asset_type", "sg_status_list"])
                seqs = self._ask("find", "Sequence", filters, ["code", "sg_status_list"])
            except Unavailable as e:
                out["why"] = out["why"] or str(e)
            else:
                found = [{"code": str(r["code"]), "type": r.get("sg_asset_type"), "status": r.get("sg_status_list")}
                         for r in assets or [] if r.get("code")]
                found.sort(key=lambda a: a["code"].lower())
                cached = self._others[key] = (time.time(), {
                    "assets": found, "sequences": [str(r["code"]) for r in seqs or [] if r.get("code")]})
        if cached:
            out["assets"] = cached[1]["assets"]
            out["sequences"] = sorted(set(out["sequences"]) | set(cached[1]["sequences"]), key=str.lower)
        return out

    def has(self, show: str, kind: str, name: str) -> bool | None:
        """Whether the show has a shot, asset or sequence of that name; None when ShotGrid can't say. A form
        that sends the kind (decision 0242) is checked against that kind alone."""
        if self.why():
            return None
        data = self.shots(show)
        if data["known_show"] is not True or data["why"]:
            return None
        want = name.strip().lower()
        if kind == "shot" and any(s["code"].lower() == want for s in data["shots"]):
            return True
        entity = {"shot": "Shot", "asset": "Asset", "sequence": "Sequence"}[kind]
        named = [["project", "is", {"type": "Project", "id": self._project(show)["id"]}], ["code", "is", name]]
        try:
            return bool(self._ask("find_one", entity, named, ["sg_status_list"]))
        except Unavailable:
            return None

    # ---------------------------------------------------------------- publishing
    def check(self, show: str, shot: str, kind: str | None = None) -> str | None:
        """Why a publish can't go to this shot, or None (also when ShotGrid can't be asked:
        Daiquiri has the last word). An asset of the show is published to as a shot is (decision 0239). `kind`
        (shot, asset or sequence), when the form said which, is the only kind looked for (decision 0242)."""
        if self.why():
            return None
        data = self.shots(show)
        if data["known_show"] is False:
            # Not an active show: it's refused only when it isn't in ShotGrid at all.
            try:
                found = self._ask("find_one", "Project", [[self.cfg.show_field, "is", show]], ["id"])
            except Unavailable:
                return None
            return None if found else f"There's no show {show} in ShotGrid."
        if kind:
            return f"There's no {kind} {shot} in {data['show']} in ShotGrid." if self.has(show, kind, shot) is False \
                else None
        if self.entity(show, shot) != "neither":
            return None
        return f"There's no shot or asset {shot} in {data['show']} in ShotGrid."

    def entity(self, show: str, name: str) -> str:
        """What a publish's name is in the show: "shot", "asset", "neither", or "unknown" when ShotGrid
        can't say (off, not answering, a show it doesn't list as active, a site that refuses the
        question). The publisher dispatches an asset another way than a shot (decision 0241)."""
        if self.why():
            return "unknown"
        data = self.shots(show)
        if data["known_show"] is False or data["why"]:
            return "unknown"
        want = name.strip().lower()
        if any(s["code"].lower() == want for s in data["shots"]):
            return "shot"
        data = self.shots(show, refresh=True)          # created since the list was loaded?
        if data["why"]:
            return "unknown"
        if any(s["code"].lower() == want for s in data["shots"]):
            return "shot"
        named = [["project", "is", {"type": "Project", "id": self._project(show)["id"]}], ["code", "is", name]]
        try:
            # A shot with a status the lists leave out, or an asset: the lists hold shots only, and a
            # Houdini file is as often in an asset (envBriarcliffSchool) as in a shot.
            if self._ask("find_one", "Shot", named, ["sg_status_list"]):
                return "shot"
            if self._ask("find_one", "Asset", named, ["sg_status_list"]):
                return "asset"
        except Unavailable:
            return "unknown"
        return "neither"

    def sequence_of(self, show: str, shot: str) -> str | None:
        """The sequence a shot is in, as ShotGrid says it (the shot's name before its number when its row names
        none), or None when ShotGrid can't be asked or the show has no such shot. The farm's publish graph builds
        a shot's pipeline context from it (decision 0311)."""
        if self.why():
            return None
        try:
            return self._entity_ref(show, "shot", shot).get("sequence")
        except (Unavailable, NotFound):
            return None

    # ---------------------------------------------------------------- published files (placeholders' menus)
    def published(self, show: str, kind: str, name: str, refresh: bool = False) -> dict:
        """What a shot, asset or sequence has published, for a placeholder's menus (decision 0293):
        {"show", "kind", "entity", "sequence", "rows": [{type, name, version, status, at, by}], "fetched_at"}.
        One find on the pipeline's published files (shotgrid.placeholders.entity, Rodeo's TankPublishedFile), as
        the pipeline's own lookup makes it: the entity's, deleted and voided versions left out. A name with the
        `_v<N>` a legacy publish ends with is read without it, as the pipeline reads it. Cached per entity
        (placeholders.ttl). Unavailable / Refused as any request; NotFound when the show has no such entity."""
        why = self.why()
        if why:
            raise Unavailable(why)
        pc = self.cfg.placeholders
        key = f"{show.strip().lower()}/{kind}/{name.strip().lower()}"
        cached = self._published.get(key)
        if self._fresh(cached, pc.ttl, "published:" + key, refresh):
            return cached[1]
        ref = self._entity_ref(show, kind, name, refresh)
        fields = ["name", pc.type_field, "version_number", "sg_status_list", "created_at", pc.user_field]
        filters = [["entity", "is", {"type": ref["type"], "id": ref["id"]}]]
        if pc.hidden_statuses:
            filters.append(["sg_status_list", "not_in", list(pc.hidden_statuses)])
        found = self._ask("find", pc.entity, filters, fields) or []
        rows = []
        for r in found:
            kind_of = r.get(pc.type_field) or (r.get("tank_type") or {}).get("name")
            if not (r.get("name") and kind_of and isinstance(r.get("version_number"), int)):
                continue
            at = r.get("created_at")
            rows.append({"type": str(kind_of), "name": re.sub(r"_v\d+$", "", str(r["name"])),
                         "version": int(r["version_number"]), "status": str(r.get("sg_status_list") or ""),
                         "at": at.isoformat() if hasattr(at, "isoformat") else (str(at) if at else None),
                         "by": str(r.get(pc.user_field) or "") or None})
        rows.sort(key=lambda r: (r["type"].lower(), r["name"].lower(), r["version"]))
        out = {"show": ref["show"], "kind": kind, "entity": ref["code"], "sequence": ref.get("sequence"),
               "rows": rows, "fetched_at": time.time()}
        self._published[key] = (out["fetched_at"], out)
        return out

    def _entity_ref(self, show: str, kind: str, name: str, refresh: bool = False) -> dict:
        """{type, id, code, show[, sequence]} of a show's shot, asset or sequence, by its code; kept once found."""
        key = f"{show.strip().lower()}/{kind}/{name.strip().lower()}"
        if key in self._entity_refs and not refresh:
            return self._entity_refs[key]
        project = self._project(show, refresh)
        if project is None:
            raise Unavailable(self.why()) if self.why() else NotFound(f"{show} isn't one of the active shows in "
                                                                       f"ShotGrid.")
        entity = {"shot": "Shot", "asset": "Asset", "sequence": "Sequence"}[kind]
        fields = ["code", "sg_sequence"] if entity == "Shot" else ["code"]
        row = self._ask("find_one", entity, [["project", "is", {"type": "Project", "id": project["id"]}],
                                             ["code", "is", name.strip()]], fields)
        if not row:
            raise NotFound(f"There's no {kind} {name} in {project['code']} in ShotGrid.")
        ref = {"type": entity, "id": row["id"], "code": str(row.get("code") or name), "show": project["code"]}
        if entity == "Shot":
            ref["sequence"] = (row.get("sg_sequence") or {}).get("name") or ref["code"].rpartition("_")[0] or None
        elif entity == "Sequence":
            ref["sequence"] = ref["code"]
        self._entity_refs[key] = ref
        return ref

    # ---------------------------------------------------------------- Versions (job inputs)
    def version(self, vid: int) -> dict:
        """A Version as a job's input: {id, code, url, frames, movie, first, last, status,
        entity_type, entity, show, sequence, shot, asset}. Paths are as ShotGrid holds them (studio
        paths); frames/movie/first/last are None when the Version has none. The sequence is
        the pipeline's, from the shot's name (<sequence>_<number>), which is what the shot's
        ShotGrid Sequence should be too (bc1's yht_1040 was imported into "child" by
        mistake). Unavailable when ShotGrid can't be asked, NotFound when it has no such
        Version."""
        why = self.why()
        if why:
            raise Unavailable(why)
        cached = self._versions.get(vid)
        if cached and time.time() - cached[0] < self.cfg.version_ttl:
            return cached[1]
        v = self._ask("find_one", "Version", [["id", "is", vid]], self._version_fields())
        if not v:
            raise NotFound(f"There's no Version {vid} in ShotGrid (or the farm's ShotGrid script can't see it).")
        out = self._version_dict(v)
        self._versions[vid] = (time.time(), out)
        return out

    def _version_fields(self) -> list[str]:
        f = self.cfg.version_fields
        return ["code", "entity", "project", "sg_status_list",
                *[f.get(k) for k in ("frames", "movie", "first", "last") if f.get(k)]]

    def _version_dict(self, v: dict) -> dict:
        """A Version as ShotGrid answered it -> what version() returns."""
        f, vid = self.cfg.version_fields, v["id"]
        ent, proj = v.get("entity") or {}, v.get("project") or {}

        def text(key):
            value = v.get(f.get(key) or "")
            return value.strip() if isinstance(value, str) and value.strip() else None

        def number(key):
            value = v.get(f.get(key) or "")
            return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

        out = {"id": vid, "code": v.get("code") or f"Version {vid}",
               "url": f"{self.cfg.url.rstrip('/')}/detail/Version/{vid}",
               "frames": text("frames"), "movie": text("movie"), "first": number("first"), "last": number("last"),
               "status": v.get("sg_status_list"), "entity_type": ent.get("type"), "entity": ent.get("name"),
               "show": self._show_of(proj), "sequence": None, "shot": None, "asset": None}
        if ent.get("type") == "Shot" and ent.get("name"):
            out["shot"] = ent["name"]
            out["sequence"] = ent["name"].rpartition("_")[0] or None
        elif ent.get("type") == "Asset" and ent.get("name"):
            out["asset"] = ent["name"]                 # published to as itself (decision 0242)
        elif ent.get("type") == "Sequence" and ent.get("name"):
            out["sequence"] = ent["name"]
        return out

    # ---------------------------------------------------------------- Playlists (Batch Submit)
    def playlist(self, pid: int) -> dict:
        """A Playlist's Versions, in its order: {id, code, url, show, versions: [as
        version()]}. The order is the playlist's own (PlaylistVersionConnection.sg_sort_order),
        else the order ShotGrid lists them in. Every Version is cached as version() would,
        for the row checks that follow. Unavailable / NotFound as version()."""
        why = self.why()
        if why:
            raise Unavailable(why)
        cached = self._playlists.get(pid)
        if cached and time.time() - cached[0] < self.cfg.version_ttl:
            return cached[1]
        pl = self._ask("find_one", "Playlist", [["id", "is", pid]], ["code", "project", "versions"])
        if not pl:
            raise NotFound(f"There's no Playlist {pid} in ShotGrid (or the farm's ShotGrid script can't see it).")
        try:
            links = self._ask("find", "PlaylistVersionConnection",
                              [["playlist", "is", {"type": "Playlist", "id": pid}]], ["version", "sg_sort_order"],
                              order=[{"field_name": "sg_sort_order", "direction": "asc"},
                                     {"field_name": "id", "direction": "asc"}])
            ids = [link["version"]["id"] for link in links or [] if link.get("version")]
        except Refused:                                   # a site without the connection's order
            ids = [v["id"] for v in pl.get("versions") or [] if v.get("id")]
        rows = self._ask("find", "Version", [["id", "in", ids]], self._version_fields()) if ids else []
        found = {r["id"]: self._version_dict(r) for r in rows or []}
        now = time.time()
        for vid, d in found.items():
            self._versions[vid] = (now, d)
        out = {"id": pid, "code": pl.get("code") or f"Playlist {pid}",
               "url": f"{self.cfg.url.rstrip('/')}/detail/Playlist/{pid}",
               "show": self._show_of(pl.get("project") or {}),
               "versions": [found[i] for i in ids if i in found]}
        self._playlists[pid] = (now, out)
        return out

    def versions(self, ids: list[int]) -> list[dict]:
        """Several Versions (picked in ShotGrid: its right-click on a selection), as
        version() gives each, in the order asked; one request for those not cached. Those
        ShotGrid doesn't have are left out. Unavailable as version()."""
        why = self.why()
        if why:
            raise Unavailable(why)
        now, out = time.time(), {}
        for vid in ids:
            cached = self._versions.get(vid)
            if cached and now - cached[0] < self.cfg.version_ttl:
                out[vid] = cached[1]
        ask = [vid for vid in dict.fromkeys(ids) if vid not in out]
        if ask:
            rows = self._ask("find", "Version", [["id", "in", ask]], self._version_fields())
            now = time.time()
            for r in rows or []:
                out[r["id"]] = d = self._version_dict(r)
                self._versions[r["id"]] = (now, d)
        return [out[vid] for vid in dict.fromkeys(ids) if vid in out]

    # ---------------------------------------------------------------- the site's fields
    def schema(self, entity: str) -> dict:
        """An entity type's fields as schema_field_read gives them ({field: {data_type,
        name, properties}}), cached as long as the list of shows. Unavailable / Refused as
        any request."""
        why = self.why()
        if why:
            raise Unavailable(why)
        cached = self._schemas.get(entity)
        if cached and time.time() - cached[0] < self.cfg.projects_ttl:
            return cached[1]
        fields = self._ask("schema_field_read", entity) or {}
        self._schemas[entity] = (time.time(), fields)
        return fields

    def steps(self, refresh: bool = False) -> list[dict]:
        """The site's pipeline steps, [{id, code, short_name, entity_type}] by code, cached as
        long as the list of shows (the Automate tab's trigger steps). Unavailable / Refused as
        any request."""
        why = self.why()
        if why:
            raise Unavailable(why)
        if not self._fresh(self._steps, self.cfg.projects_ttl, "steps", refresh):
            rows = self._ask("find", "Step", [], ["code", "short_name", "entity_type"])
            found = [{"id": r["id"], "code": str(r["code"]), "short_name": str(r.get("short_name") or ""),
                      "entity_type": str(r.get("entity_type") or "")} for r in rows or [] if r.get("code")]
            found.sort(key=lambda s: (s["code"].lower(), s["entity_type"], s["id"]))
            self._steps = (time.time(), found)
        return self._steps[1]

    def remember(self, versions: list[dict]) -> None:
        """Versions found otherwise (a query), cached as version() caches them, for the row
        checks that follow."""
        now = time.time()
        for v in versions:
            self._versions[v["id"]] = (now, v)

    def ask(self, method: str, *args, **kwargs):
        """A read made elsewhere in the package (the query): as the lookups' own, one at a
        time, Refused or Unavailable when ShotGrid refuses or doesn't answer."""
        why = self.why()
        if why:
            raise Unavailable(why)
        return self._ask(method, *args, **kwargs)

    def project(self, show: str, refresh: bool = False) -> dict | None:
        """An active show's {code, name, id}, or None."""
        return self._project(show, refresh)

    def version_fields(self) -> list[str]:
        return self._version_fields()

    def version_dict(self, v: dict) -> dict:
        return self._version_dict(v)

    def _show_of(self, project: dict) -> str | None:
        """A project's show code (tank_name): from the cached list of shows, else asked."""
        if not project.get("id"):
            return None
        known = next((p for p in (self._projects[1] if self._projects else []) if p.get("id") == project["id"]), None)
        if known:
            return known["code"]
        if project["id"] in self._show_codes:
            return self._show_codes[project["id"]]
        try:
            row = self._ask("find_one", "Project", [["id", "is", project["id"]]], [self.cfg.show_field, "tank_name"])
        except Unavailable:
            return None
        code = (row or {}).get(self.cfg.show_field) or (row or {}).get("tank_name")
        if code:
            self._show_codes[project["id"]] = str(code)
        return str(code) if code else None
