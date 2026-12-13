"""The gateway's Griptape Cloud adapter (decision 0086), against the Griptape Cloud stand-in
(tools/mock_griptape.py) in memory: the adapter's calls and refusals, the guard that keeps
everything on this machine until `live: true`, what a run records (never the clip itself), the
gateway agent with the manager in this process (a job end to end, failures, budget stops,
cancels), and the key, which reaches the stand-in and appears nowhere else. Nothing here ever
reaches Griptape Cloud.

    python -m unittest tests.test_griptape -v
"""

import asyncio
import importlib.util
import json
import logging
import os
import shutil
import sys
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

import yaml
try:
    from PIL import Image
except ImportError:                     # the gateway tests need it only for the clip's frames
    Image = None

from comfyfarm.config import AgentConfig, Config
from comfyfarm.definitions import Definition, DefinitionRegistry
from comfyfarm.manager.db import JobStore
from comfyfarm.manager.desk import Desk
from comfyfarm.manager.events import EventBus
from comfyfarm.manager.farm import Farm, FarmError

try:   # the gateway talks to providers with httpx
    import httpx
    from comfyfarm.agent.agent import Agent
    from comfyfarm.runners.api import ApiError
    from comfyfarm.runners.api import griptape as G
    from comfyfarm.runners.api.runner import ApiRunner
    from tests.test_api_runner import Flaky, Logged, RecordingLink, Tmp
    from tests.test_publish import FAKE_DISPATCH, OUT, PLATE, TEMPLATE
except ImportError:   # pragma: no cover
    Agent = None
    Tmp = unittest.TestCase

REPO = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("mock_griptape", REPO / "tools" / "mock_griptape.py")
mock_gt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mock_gt)

KEY = "gt-mock-3f9a1c7e:77d0e5b2a41c9f08"     # what the stand-in takes; it must appear nowhere else
BASE = "http://127.0.0.1:8190"
GATEWAY = "wrk1125l-gateway"
SHIPPED = REPO / "workflows" / "ltx_alpha_griptape"
ENDPOINT = "ltx/video-alpha-gen"
# A definition for the adapter's checks, which the tests bend; the shipped one is workflows/ltx_alpha_griptape.
DEFINITION = """\
id: ltx_alpha_griptape
label: LTX alpha generation (Griptape Cloud)
description: A matte of a clip, for the tests.
tag: ltxalpha
task: masking
provider: griptape
class: interactive
limits: {max_minutes: 30}
models: [{file: ltx/video-alpha-gen, licence: griptape-cloud}]
cost: {unit: second, price: 0.10, provider_price: false, quantity: {input: seconds}}
publish: false
shotgrid: false
work_resolution: 1920
params:
  input:
    type: input
    takes: video
    label: Clip
    required: true
    primary: true
    seconds: {min: 1, max: 60}
  output_path:
    type: output_folder
    label: Output folder
writes:
  frames: {ext: png, video: true}
runner:
  type: api
  endpoint: ltx/video-alpha-gen
  upload: {input: video_uri}
  send: {}
  fixed: {}
"""


def definition(folder: Path, text: str = DEFINITION) -> Definition:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "process.yaml").write_text(text, encoding="utf-8")
    return Definition(folder)


@unittest.skipIf(Agent is None, "the gateway needs httpx")
class GriptapeAdapter(Tmp):
    def setUp(self):
        super().setUp()
        self.mock = mock_gt.MockGriptape(KEY, BASE)

    def adapter(self, keys=None, url=BASE, transport=None, **kw):
        return G.Adapter({"requests": KEY} if keys is None else keys, url=url,
                         transport=transport or self.mock.transport(), **kw)

    def clip(self, size: int = 2048) -> str:
        path = self.tmp / "clip.mp4"
        path.write_bytes(mock_gt.tiny_mp4()[:size] if size <= 2048 else b"\x00" * size)
        return str(path)

    def test_a_job_there_and_back(self):
        async def go():
            a = self.adapter()
            token = await a.upload(self.clip(), "video/mp4")
            body = a.body({"endpoint": ENDPOINT, "upload": {"input": "video_uri"}}, {}, {"input": [token]})
            req = await a.submit(ENDPOINT, body)
            self.assertEqual(req["endpoint"], ENDPOINT)
            self.assertEqual(await a.status(req), {"state": "done", "metrics": {}})
            result = await a.result(req)
            urls = a.outputs(result)
            self.assertEqual(len(urls), 1)
            self.assertIn("/matte.mp4", urls[0])
            dest = str(self.tmp / "matte.mp4")
            await a.download(urls[0], dest)
            self.assertEqual(Path(dest).read_bytes()[4:8], b"ftyp")
            await a.close()
            return req
        req = asyncio.run(go())
        sent = self.mock.generations[req["id"]]
        self.assertGreater(sent["input_bytes"], 0)                       # the clip itself reached it
        self.assertEqual(sent["direct"], "true")                         # asked not to host the result on Azure
        calls = self.mock.calls
        self.assertEqual([(c["method"], c["path"].split("/v2/")[-1][:6]) for c in calls[:3]],
                         [("POST", "models"), ("GET", "genera"), ("GET", "genera")])
        # The proxy's calls carry the key; the signed file link does not.
        self.assertTrue(all(c["keyed"] for c in calls if c["path"].startswith("/api/")))
        self.assertFalse(calls[-1]["keyed"])
        self.assertTrue(calls[-1]["path"].startswith("/files/"))

    def test_what_a_run_records_is_a_placeholder_not_the_clip(self):
        async def go():
            a = self.adapter()
            first, second = await a.upload(self.clip(), "video/mp4"), await a.upload(self.clip(), "video/mp4")
            self.assertNotEqual(first, second)                           # two jobs may send the same clip
            self.assertTrue(first.startswith(G.PLACEHOLDER))
            body = a.body({"endpoint": ENDPOINT, "upload": {"input": "video_uri"}}, {}, {"input": [first]})
            self.assertEqual(body, {"model": "ltx:video-alpha-gen", "payload": {"video_uri": first}})
            self.assertNotIn("base64", json.dumps(body))
            await a.submit(ENDPOINT, body)
            with self.assertRaises(ApiError) as e:                       # sent once: its input is gone
                await a.submit(ENDPOINT, body)
            self.assertEqual(e.exception.kind, "refused")
            await a.close()
        asyncio.run(go())

    def test_a_clip_over_the_inline_limit_is_refused_saying_how_to_shrink_it(self):
        async def go():
            a = self.adapter()
            with self.assertRaises(ApiError) as e:
                await a.upload(self.clip(G.INLINE_MAX + 1), "video/mp4")
            return e.exception
        e = asyncio.run(go())
        self.assertEqual(e.kind, "refused")
        self.assertIn("takes a clip of up to 11.2 MB", str(e))
        self.assertIn("a shorter range or a smaller work_resolution", str(e))
        self.assertEqual(self.mock.calls, [])                            # nothing was sent

    def test_what_griptape_says_when_it_refuses(self):
        async def refuse(**kw):
            a = self.adapter(**kw)
            token = await a.upload(self.clip(), "video/mp4")
            body = a.body({"endpoint": ENDPOINT, "upload": {"input": "video_uri"}}, {}, {"input": [token]})
            with self.assertRaises(ApiError) as e:
                await a.submit(ENDPOINT, body)
            return e.exception
        e = asyncio.run(refuse(keys={"requests": "wrong-key"}))
        self.assertEqual(e.kind, "refused")
        self.assertIn("refused the gateway's key", str(e))
        self.assertIn("check keys.requests in gateway.yaml", str(e))
        self.assertNotIn("wrong-key", str(e))
        self.mock.mode = "budget"                                        # a budget, not the key: 403 as Cloud sends it
        e = asyncio.run(refuse())
        self.assertEqual(e.kind, "refused")
        self.assertIn("budget stopped it", str(e))
        self.assertIn("Rodeo monthly", str(e))
        self.assertNotIn("key", str(e))
        self.mock.mode = ""

        def answer(status, body):
            return httpx.MockTransport(lambda request: httpx.Response(status, json=body))
        e = asyncio.run(refuse(transport=answer(422, {"detail": [{"loc": ["body", "video_uri"], "msg": "bad"}]})))
        self.assertEqual((e.kind, str(e)), ("refused", "Griptape Cloud refused it: bad"))
        e = asyncio.run(refuse(transport=answer(400, {"status_detail": {"details": "the video is too short"}})))
        self.assertEqual(str(e), "Griptape Cloud refused it: the video is too short")
        async def no_sleep(seconds):
            return None
        with mock.patch.object(G.asyncio, "sleep", no_sleep):
            e = asyncio.run(refuse(transport=answer(429, {})))
        self.assertEqual(e.kind, "refused")                              # submit says refused once its tries are used
        e = asyncio.run(refuse(transport=answer(500, {"detail": "boom"})))
        self.assertEqual(e.kind, "refused")
        self.assertIn("had a problem", str(e))
        e = asyncio.run(refuse(transport=answer(201, {"nothing": 1})))
        self.assertEqual(e.kind, "unknown")                              # it may have the job: never sent again

    def test_how_a_generation_ends(self):
        async def run(mode):
            self.mock.mode = mode
            a = self.adapter()
            token = await a.upload(self.clip(), "video/mp4")
            req = await a.submit(ENDPOINT, a.body({"endpoint": ENDPOINT, "upload": {"input": "video_uri"}}, {}, {"input": [token]}))
            return await a.status(req)
        failed = asyncio.run(run("fail"))
        self.assertEqual((failed["state"], failed["error_type"]), ("failed", "failed"))
        self.assertEqual(failed["error"], "The model could not process the video: no foreground found")
        errored = asyncio.run(run("error"))
        self.assertEqual((errored["state"], errored["error"]), ("failed", "it ended as ERRORED, with no reason given"))
        self.assertEqual(asyncio.run(run("slow"))["state"], "running")
        self.mock.paused = True
        self.assertEqual(asyncio.run(run(""))["state"], "queued")

    def test_cancel_works_only_while_it_is_queued(self):
        async def go():
            a = self.adapter()
            token = await a.upload(self.clip(), "video/mp4")
            body = a.body({"endpoint": ENDPOINT, "upload": {"input": "video_uri"}}, {}, {"input": [token]})
            self.mock.paused = True
            queued = await a.submit(ENDPOINT, body)
            self.assertEqual(await a.cancel(queued), "removed")
            status = await a.status(queued)
            self.assertEqual((status["state"], status["error_type"]), ("failed", "client_cancelled"))
            self.mock.paused = False
            self.mock.mode = "slow"
            token = await a.upload(self.clip(), "video/mp4")
            running = await a.submit(ENDPOINT, a.body({"endpoint": ENDPOINT, "upload": {"input": "video_uri"}}, {}, {"input": [token]}))
            self.assertEqual(await a.cancel(running), "completed")       # it left the queue: it runs on, billed
            asked = len(self.mock.calls)
            status = await a.status(running)                             # the gateway stops waiting for it
            self.assertEqual((status["state"], status["error_type"]), ("failed", "client_cancelled"))
            self.assertEqual(len(self.mock.calls), asked)
            self.assertEqual(await a.cancel({"id": "00000000-0000-0000-0000-000000000000"}), "unknown")
        asyncio.run(go())

    def test_a_link_that_ran_out_is_said_so(self):
        async def go():
            a = self.adapter()
            token = await a.upload(self.clip(), "video/mp4")
            req = await a.submit(ENDPOINT, a.body({"endpoint": ENDPOINT, "upload": {"input": "video_uri"}}, {}, {"input": [token]}))
            url = a.outputs(await a.result(req))[0]
            self.mock.expired = True                                     # they last an hour
            with self.assertRaises(ApiError) as e:
                await a.download(url, str(self.tmp / "late.mp4"))
            return e.exception
        e = asyncio.run(go())
        self.assertEqual(e.kind, "refused")
        self.assertIn("has expired (they last an hour)", str(e))

    def test_nothing_leaves_this_machine_until_live(self):
        """Decision 0086, as for fal.ai (0062): jobs go to Griptape Cloud itself only with live: true."""
        off = G.Adapter({"requests": KEY}, transport=self.mock_transport())            # no stand-in, not live
        self.assertEqual(off.problems(), [G.OFF])
        both = G.Adapter({"requests": KEY}, url=BASE, live=True, transport=self.mock_transport())
        self.assertEqual(both.problems(), [G.BOTH])
        away = G.Adapter({"requests": KEY}, url="http://10.1.2.3:8190", transport=self.mock_transport())
        self.assertEqual(away.problems(), [G.OFF])              # a stand-in must be on this machine
        live = G.Adapter({"requests": KEY}, live=True, transport=self.mock_transport())
        self.assertEqual((live.problems(), live.proxy), ([], G.PROXY))

        async def go():
            for a in (off, both):
                with self.assertRaises(ApiError) as e:
                    await a.status({"id": "6296f9f1-3f6e-44ca-a31d-0a9893c4c5d6"})
                self.assertIn("won't send anything to", str(e.exception))
        asyncio.run(go())
        self.assertEqual(self.mock.calls, [])

    def mock_transport(self):
        return self.mock.transport()

    def test_a_live_adapter_sends_the_key_to_griptape_and_downloads_from_its_storage_only(self):
        live = G.Adapter({"requests": KEY}, live=True, transport=self.mock_transport())
        self.assertTrue(live._may_send("https://cloud.griptape.ai/api/proxy/v2/models/x", "key"))
        self.assertFalse(live._may_send("http://cloud.griptape.ai/api/proxy/v2/models/x", "key"))      # https only
        self.assertFalse(live._may_send("https://evil.example/api/proxy/v2/models/x", "key"))          # the key's host
        self.assertTrue(live._may_send("https://storage.googleapis.com/ltxv-api-ephemeral-prd/a/matte.mp4?X=1"))
        self.assertFalse(live._may_send("https://gtcazureservicesaprod.blob.core.windows.net/a/0.mp4"))
        self.assertFalse(live._may_send("https://storage.googleapis.com.evil.example/a.mp4"))

        async def go():
            with self.assertRaises(ApiError) as e:
                await live.download("https://evil.example/matte.mp4", str(self.tmp / "x.mp4"))
            self.assertIn("storage.googleapis.com", str(e.exception))
        asyncio.run(go())
        self.assertEqual(self.mock.calls, [])


@unittest.skipIf(Agent is None, "the gateway needs httpx")
class GriptapeDefinitions(Tmp):
    def problems(self, text: str):
        return G.check(definition(self.tmp / "d", text))

    def test_the_reviewed_definition_has_nothing_wrong(self):
        self.assertEqual(self.problems(DEFINITION), [])
        movie = DEFINITION.replace("frames: {ext: png, video: true}", "movie: {ext: mp4}")
        self.assertEqual(self.problems(movie), [])

    def test_what_is_wrong_is_said(self):
        other = DEFINITION.replace("endpoint: ltx/video-alpha-gen", "endpoint: ltx/video-other")
        self.assertIn("no reviewed model ltx/video-other", self.problems(other)[0])
        wrong_field = DEFINITION.replace("upload: {input: video_uri}", "upload: {input: video_url}")
        self.assertIn("has no input video_url: it has video_uri", self.problems(wrong_field)[0])
        image = DEFINITION.replace("takes: video", "takes: image")
        self.assertIn("needs takes: video", " ".join(self.problems(image)))
        fixed = DEFINITION.replace("fixed: {}", "fixed: {output_format: png}")
        self.assertIn("has no field output_format", " ".join(self.problems(fixed)))
        mov = DEFINITION.replace("frames: {ext: png, video: true}", "movie: {ext: mov}")
        self.assertIn("writes.movie.ext", " ".join(self.problems(mov)))
        images = DEFINITION.replace("frames: {ext: png, video: true}", "frames: {ext: png}")
        self.assertIn("the video is written as a movie", " ".join(self.problems(images)))

    def test_the_provider_is_an_api_provider_with_one_key(self):
        from comfyfarm import catalog as C
        p = C.current().providers["griptape"]
        self.assertEqual((p.runner, p.target, p.adapter, p.keys, p.offsite, p.lanes),
                         ("api", "gateway", "griptape", ("requests",), True, 2))


@unittest.skipIf(Agent is None, "the gateway needs httpx")
class TheShippedDefinition(Tmp):
    def wf(self) -> Definition:
        return Definition(SHIPPED)

    def test_it_has_nothing_wrong_and_the_adapter_agrees(self):
        wf = self.wf()
        self.assertEqual(wf.problems, [])
        self.assertEqual(G.check(wf), [])
        self.assertEqual((wf.provider, wf.task, wf.api["endpoint"], wf.api["upload"]),
                         ("griptape", "masking", ENDPOINT, {"input": "video_uri"}))

    def test_what_it_takes_and_writes(self):
        wf = self.wf()
        self.assertEqual((wf.port.takes, wf.port.seconds, wf.frames_from_video, wf.frames_ext),
                         ("video", {"max": 120}, True, "png"))
        self.assertEqual((wf.work_resolution, wf.limits["max_minutes"]), (1920, 60))
        self.assertEqual(wf.models, [{"file": "ltx/video-alpha-gen", "licence": "griptape-cloud"}])

    def test_it_is_priced_per_second_of_the_clip(self):
        cost = self.wf().cost
        self.assertEqual((cost["unit"], cost["price"], cost["provider_price"], cost["quantity"]),
                         ("second", 0.20, False, {"input": "seconds"}))

    def test_it_is_in_the_menus_under_griptape_cloud(self):
        from comfyfarm import catalog as C
        cat = C.current()
        self.assertEqual(cat.place("masking", "griptape"), "Griptape Cloud > Masking")
        self.assertEqual(cat.problems("masking", "griptape", "api", True), [])


@unittest.skipIf(Agent is None or Image is None, "the gateway needs httpx and Pillow")
class GatewayHarness(Tmp):
    """The manager and the gateway agent in this process, against the stand-in; the definitions in
    DEFINITIONS (folders of workflows/) are the ones the farm knows."""

    DEFINITIONS = ("ltx_alpha_griptape",)

    def setUp(self):
        super().setUp()
        self.root = root = str(self.tmp).replace("\\", "/")
        for name in self.DEFINITIONS:
            shutil.copytree(REPO / "workflows" / name, self.tmp / "workflows" / name)
        (self.tmp / "shows" / "out").mkdir(parents=True)
        # Griptape Cloud is outside Rodeo: the farm's policy must allow it for the show (decision 0058).
        (self.tmp / "policy.yaml").write_text(
            "version: 1\nproviders:\n  - {name: pilot-on-rnd, shows: [rnd, out], allow: [griptape], reason: The pilot}\n"
            "budgets:\n  rules:\n  - {name: pilot-rnd, shows: [rnd, out], cap: 50, reason: The pilot}\n",
            encoding="utf-8")
        self.cfg = Config.model_validate({
            "database": f"{root}/farm.db", "workers": [], "workflows_dir": f"{root}/workflows",
            "convert": {"scratch_dir": f"{root}/scratch"}, "preview": {"enabled": False},
            "provenance": {"enabled": True},
            "paths": {"mappings": [{"posix": f"{root}/shows", "windows": f"{root}/shows"}]},
            "providers": {"enabled": ["griptape"]}, "policy": {"enabled": True, "file": f"{root}/policy.yaml"}})
        keys = self.tmp / "keys" / "griptape_cloud.key"
        keys.parent.mkdir()
        keys.write_text(KEY + "\n", encoding="utf-8")
        os.chmod(keys, 0o600)
        self.keys = keys
        self.mock = mock_gt.MockGriptape(KEY, BASE)
        self.transport = Flaky(self.mock.transport())
        self.said: list[str] = []
        self.log = Logged()
        root_log = logging.getLogger()
        self.addCleanup(setattr, root_log, "level", root_log.level)
        root_log.addHandler(self.log)
        root_log.setLevel(logging.DEBUG)
        self.addCleanup(root_log.removeHandler, self.log)
        self.loop = asyncio.new_event_loop()
        self.addCleanup(self.loop.close)
        self.store = JobStore(self.tmp / "farm.db")
        self.farm = Farm(self.cfg, self.store, DefinitionRegistry(self.tmp / "workflows"), EventBus())
        self.desk = Desk(self.farm)
        self.wait(self.farm.start())
        self.gateways: list = []
        self.addCleanup(self.stop_all)

    def stop_all(self):
        for g in self.gateways:
            self.wait(g.stop())
        self.wait(self.farm.stop())
        self.store.close()

    def wait(self, coro):
        return self.loop.run_until_complete(coro)

    def gateway(self, **gt):
        cfg = AgentConfig(name=GATEWAY, base_dir=self.root, heartbeat_wait=0, retry_seconds=0.05,
                          workflows_dir=f"{self.root}/workflows",
                          paths={"mappings": [{"posix": f"{self.root}/shows", "windows": f"{self.root}/shows"}]},
                          convert={"scratch_dir": f"{self.root}/scratch-gateway"},
                          gateway={"enabled": True, "account": "test-pilot", "runs_dir": f"{self.root}/api_runs",
                                   "poll_seconds": 0.01,
                                   "providers": {"griptape": {"url": BASE, "keys": {"requests": str(self.keys)},
                                                              **gt}}})
        g = Agent(cfg, RecordingLink(self.desk, self.said), runners=[ApiRunner(cfg, transport=self.transport)])
        self.gateways.append(g)
        self.wait(g._hello())
        return g

    def beat(self, g):
        async def go():
            await g._obey(await g._heartbeat())
        self.wait(go())

    def until(self, pred, what="condition", timeout=10.0):
        async def go():
            end = time.time() + timeout
            while time.time() < end:
                if pred():
                    return
                await asyncio.sleep(0.01)
            self.fail(f"timed out waiting for {what}")
        self.wait(go())

    def clip_frames(self, count: int = 48, first: int = 1001) -> str:
        folder = self.tmp / "shows" / "clip"
        folder.mkdir(exist_ok=True)
        for n in range(first, first + count):
            Image.new("RGB", (64, 36), (n % 256, 40, 90)).save(folder / f"plate.{n:04d}.png")
        return f"{self.root}/shows/clip/plate.%04d.png {first}-{first + count - 1}"

    def submit(self, count: int = 48) -> str:
        values = {"input": self.clip_frames(count), "output_path": f"{self.root}/shows/out"}
        return self.farm.submit("ltx_alpha_griptape", values, "ann", show="rnd")["id"]

    def job(self, jid) -> dict:
        return self.store.get(jid)

    def ended(self, jid, status="done") -> dict:
        self.until(lambda: self.job(jid)["status"] in ("done", "failed", "cancelled", "lost"), f"job {jid} to end")
        j = self.job(jid)
        self.assertEqual(j["status"], status, j.get("error"))
        return j



@unittest.skipIf(Agent is None or Image is None, "the gateway needs httpx and Pillow")
class TheGriptapeGateway(GatewayHarness):
    def test_it_checks_in_with_its_lanes(self):
        self.gateway()
        a = self.desk.agents[GATEWAY]
        self.assertEqual((a.lanes, a.capacity, a.online, a.checked, a.problems), ({"griptape": 2}, 2, True, True, {}))

    def test_a_job_end_to_end(self):
        g = self.gateway()
        jid = self.submit()
        self.beat(g)
        j = self.ended(jid)
        out = j["outputs"]
        self.assertEqual((out["frames"], out["first"]), (24, 1001))          # the stand-in's second of matte, as frames
        frame = Path(out["frame_pattern"] % 1001)
        self.assertEqual(frame.name, "plate.ltxalpha_v001.1001.png")
        self.assertTrue(frame.is_file(), sorted(os.listdir(frame.parent)))
        self.assertEqual(j["gpu"], "gateway")
        self.assertEqual([n for n in os.listdir(frame.parent) if n.startswith("_comfyfarm")], [])
        (gen,) = self.mock.generations.values()
        self.assertEqual((gen["model"], gen["direct"]), ("ltx:video-alpha-gen", "true"))
        self.assertGreater(gen["input_bytes"], 1000)                        # the clip, made one MP4 by the gateway
        provenance = json.loads(Path(out["provenance"]).read_text(encoding="utf-8"))
        ran = provenance["ran"]["runner"]
        self.assertEqual((ran["backend"], ran["provider"], ran["endpoint"], ran["request_id"], ran["account"]),
                         ("api", "griptape", ENDPOINT, gen["id"], "test-pilot"))
        spend = self.store.spend_of(jid)                                     # held by the definition's price
        self.assertEqual((spend["state"], spend["request_id"], spend["account"], spend["reached"]),
                         ("charged", gen["id"], "test-pilot", "yes"))
        self.assertEqual(round(spend["amount"], 4), 0.4)                     # 48 frames at 24 fps: 2 s at $0.20

    def test_what_the_run_folder_and_the_manager_hold_is_a_placeholder(self):
        g = self.gateway()
        self.mock.mode = "slow"
        jid = self.submit()
        self.beat(g)
        self.until(lambda: self.job(jid)["status"] == "running", "running")
        run = next((self.tmp / "api_runs").iterdir())
        request = (run / "request.json").read_text(encoding="utf-8")
        self.assertIn(G.PLACEHOLDER, request)
        self.assertNotIn("base64", request)
        for said in self.said:
            self.assertNotIn("base64", said)
        self.assertNotIn("base64", json.dumps(self.store.get(jid), default=str))

    def test_a_show_no_rule_allows_is_refused_before_it_queues(self):
        """Decision 0058: Griptape Cloud is outside Rodeo, so every show but those a rule allows is refused."""
        values = {"input": self.clip_frames(), "output_path": f"{self.root}/shows/out"}
        with self.assertRaises(FarmError) as e:
            self.farm.submit("ltx_alpha_griptape", values, "ann", show="raa")
        self.assertIn("Griptape Cloud", str(e.exception))
        self.assertIn("no policy rule allows it", str(e.exception))
        self.assertEqual(self.mock.calls, [])

    def test_the_estimate_is_the_definitions_price_and_the_cap_holds_it(self):
        jid = self.submit()                                                  # 48 frames at 24 fps: 2 seconds
        cost = self.job(jid)["info"]["cost"]
        self.assertEqual((cost["quantity"], cost["unit"], cost["unit_price"], round(cost["amount"], 4), cost["source"]),
                         (2.0, "second", 0.2, 0.4, "definition"))
        self.assertEqual((cost["budget"]["show"], cost["budget"]["cap"]), ("rnd", 50.0))

    def test_what_griptape_refuses_fails_the_job(self):
        g = self.gateway()
        self.mock.mode = "fail"
        failed = self.submit()
        self.beat(g)
        self.assertEqual(self.ended(failed, "failed")["error"],
                         "Griptape Cloud couldn't run it (failed): The model could not process the video: no "
                         "foreground found")
        self.assertEqual(self.store.spend_of(failed)["state"], "charged")      # it reached Griptape: held until known
        self.mock.mode = "budget"
        stopped = self.submit()
        self.beat(g)
        error = self.ended(stopped, "failed")["error"]
        self.assertIn("budget stopped it", error)
        self.assertIn("Rodeo monthly", error)

    def test_cancelled_in_the_queue_and_while_running(self):
        g = self.gateway()
        self.mock.paused = True
        queued = self.submit()
        self.beat(g)
        self.until(lambda: self.job(queued)["status"] == "dispatched", "dispatched")
        self.wait(self.farm.cancel(queued))
        self.beat(g)
        self.ended(queued, "cancelled")
        self.assertTrue(next(iter(self.mock.generations.values()))["cancelled"])
        self.mock.paused = False
        self.mock.mode = "slow"
        running = self.submit()
        self.beat(g)
        self.until(lambda: self.job(running)["status"] == "running", "running")
        self.wait(self.farm.cancel(running))
        self.beat(g)
        self.ended(running, "cancelled")
        self.assertFalse(list(self.mock.generations.values())[1]["cancelled"])    # it ran on at Griptape, and is billed

    def test_the_key_reaches_the_stand_in_and_appears_nowhere_else(self):
        """The requests key reaches the stand-in, and is in no log line, no message to the manager,
        no job, no run folder, no output and no other file the farm wrote."""
        g = self.gateway()
        good = self.submit()
        self.beat(g)
        self.ended(good)
        self.mock.mode = "fail"
        bad = self.submit()
        self.beat(g)
        self.ended(bad, "failed")
        self.wait(g.stop())
        self.gateways.remove(g)
        self.assertTrue(any(c["keyed"] for c in self.mock.calls))
        for text in self.log.lines + self.said:
            self.assertNotIn(KEY, text)
        for jid in (good, bad):
            self.assertNotIn(KEY, json.dumps([self.job(jid), self.store.events(jid)], default=str))
        for path in self.tmp.rglob("*"):
            if path.is_file() and path != self.keys:
                self.assertNotIn(KEY.encode(), path.read_bytes(), path)

    def test_the_clip_is_made_as_good_as_the_limit_allows(self):
        """Decision 0087: Griptape's inline limit is the adapter's clip_limit, so the gateway makes the
        clip at the best setting that fits, and the job says it wasn't the near-lossless one."""
        from comfyfarm.fileio import preview as PV
        from comfyfarm.config import ConvertConfig
        folder = self.tmp / "shows" / "noise"
        folder.mkdir()
        for n in range(1001, 1049):
            Image.frombytes("RGB", (160, 96), os.urandom(160 * 96 * 3)).save(folder / f"plate.{n:04d}.png")
        sizes = {}
        for crf in (12, 18, 23):
            dst = str(self.tmp / f"measure{crf}.mp4")
            asyncio.run(PV.make_clip(str(folder / "plate.####.png"), list(range(1001, 1049)), "24/1", dst,
                                     ConvertConfig(), crf))
            sizes[crf] = os.path.getsize(dst)
        limit = (sizes[18] + sizes[23]) // 2                                # 12 and 18 are too big, 23 fits
        with mock.patch.object(G, "INLINE_MAX", limit):
            g = self.gateway()
            jid = self.farm.submit("ltx_alpha_griptape", {"input": f"{self.root}/shows/noise/plate.%04d.png 1001-1048",
                                                          "output_path": f"{self.root}/shows/out"}, "ann",
                                   show="rnd")["id"]
            self.beat(g)
            j = self.ended(jid)
        (gen,) = self.mock.generations.values()
        self.assertLessEqual(gen["input_bytes"], limit)                     # it fitted, and was sent
        self.assertTrue(any("encoded at CRF 23" in w and "limit" in w for w in j["warnings"]), j["warnings"])

    def test_a_clip_that_fits_at_once_says_nothing(self):
        g = self.gateway()
        jid = self.submit()
        self.beat(g)
        j = self.ended(jid)
        self.assertEqual([w for w in j["warnings"] if "encoded at CRF" in w], [])

    def test_a_clip_over_the_limit_fails_before_anything_is_sent(self):
        with mock.patch.object(G, "INLINE_MAX", 1000):                      # any clip is over it
            g = self.gateway()
            jid = self.submit()
            self.beat(g)
            error = self.ended(jid, "failed")["error"]
        self.assertIn("Uploading", error)
        self.assertIn("a shorter range or a smaller work_resolution", error)
        self.assertEqual(self.mock.generations, {})                         # nothing reached Griptape
        self.assertEqual([c for c in self.mock.calls if c["path"].startswith("/api/")], [])


@unittest.skipIf(Agent is None, "the gateway needs httpx")
class TheGatewaysCheck(Tmp):
    """`comfyfarm agent --config gateway.yaml --check` (decision 0088): a gateway that serves only
    fal.ai isn't failing for a Griptape definition it has no lanes for; one that serves Griptape checks it."""

    def check(self, **providers):
        import contextlib
        import io
        from comfyfarm import cli
        cfg = AgentConfig(name="gw", base_dir=str(self.tmp), gateway={"enabled": True, "account": "test-pilot",
                          "providers": providers})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            bad = cli.check_gateway(cfg)
        return bad, out.getvalue()

    def key(self, name: str) -> str:
        path = self.tmp / "keys" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(KEY + "\n", encoding="utf-8")
        os.chmod(path, 0o600)
        return str(path)

    def test_a_gateway_with_only_fal_isnt_failing_for_griptape(self):
        bad, text = self.check(fal={"url": "http://127.0.0.1:8189", "keys": {"requests": self.key("fal.key")}})
        self.assertEqual(bad, 0, text)
        self.assertIn("[ -- ] API definition ltx_alpha_griptape: not sent by this gateway, which has no lanes for "
                      "griptape (providers.griptape in gateway.yaml)", text)

    def test_a_gateway_with_griptape_checks_its_definition(self):
        bad, text = self.check(griptape={"url": BASE, "keys": {"requests": self.key("gt.key")}})
        self.assertEqual(bad, 0, text)
        self.assertIn(f"[ ok ] griptape: 2 lane(s), sent to {BASE}, its keys read (account test-pilot)", text)
        self.assertIn("[ ok ] API definition ltx_alpha_griptape: the gateway can send it", text)
        self.assertNotIn(KEY, text)

    def test_a_definition_that_is_broken_still_fails_where_it_has_no_lanes(self):
        broken = self.tmp / "workflows"
        shutil.copytree(REPO / "workflows" / "ltx_alpha_griptape", broken / "ltx_alpha_griptape")
        text = (broken / "ltx_alpha_griptape" / "process.yaml").read_text(encoding="utf-8")
        (broken / "ltx_alpha_griptape" / "process.yaml").write_text(
            text.replace("endpoint: ltx/video-alpha-gen", "endpoint: ltx/video-other"), encoding="utf-8")
        import contextlib
        import io
        from comfyfarm import cli
        cfg = AgentConfig(name="gw", base_dir=str(self.tmp), workflows_dir=str(broken),
                          gateway={"enabled": True, "providers": {"griptape": {"url": BASE, "keys": {
                              "requests": self.key("gt.key")}}}})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            bad = cli.check_gateway(cfg)
        self.assertEqual(bad, 1, out.getvalue())
        self.assertIn("no reviewed model ltx/video-other", out.getvalue())


@unittest.skipIf(Agent is None, "the gateway needs httpx")
class ThePublishing(Tmp):
    """The Griptape definition is published through Daiquiri like the ComfyUI ones (decision 0088):
    the forms offer it, with the global template, and a finished job is dispatched."""

    def setUp(self):
        super().setUp()
        templates = self.tmp / "publishTemplates" / "Nuke"
        (templates / "_global").mkdir(parents=True)
        shutil.copy(TEMPLATE, templates / "_global" / "default.nk")
        fake = self.tmp / "dispatchGraph.py"
        fake.write_text(FAKE_DISPATCH)
        self.calls = self.tmp / "calls.jsonl"
        cmd = (f"CALLS={self.calls} {sys.executable} {fake} update_and_render_nuke --description {{description}} "
               f"--step {{step}} --entities {{shot}} --workfile {{workfile}} --owner {{user}} --frameRange {{frames}} "
               f"--show {{show}}")
        self.cfg = Config.model_validate({
            "workers": [], "database": str(self.tmp / "farm.db"),
            "publish": {"enabled": True, "dry_run": False, "templates": str(templates),
                        "staging": str(templates / ".staging"), "shell": ["/bin/sh", "-c"], "command": cmd,
                        "show_folder": str(self.tmp / "shows" / "{show}")}})
        (self.tmp / "shows" / "bri3").mkdir(parents=True)
        self.store = JobStore(self.tmp / "farm.db")
        self.addCleanup(self.store.close)
        self.farm = Farm(self.cfg, self.store, DefinitionRegistry(REPO / "workflows"), EventBus())
        self.pub = self.farm.publisher

    def test_the_forms_offer_it(self):
        wf = self.farm.registry.get("ltx_alpha_griptape")
        self.assertIsNone(self.pub.not_published(wf))
        self.assertEqual(self.pub.publish_info(wf),
                         {"step": "ai", "graph": "update_and_render_nuke", "dispatch": False})
        o = self.pub.options("ltx_alpha_griptape")
        self.assertEqual((o["why"], o["templates"], o["template"], o["step"]), (None, ["_global/default"],
                                                                             "_global/default", "ai"))

    def test_a_template_saved_for_it_comes_first(self):
        own = Path(self.cfg.publish.templates) / "ltx_alpha_griptape"
        own.mkdir()
        shutil.copy(TEMPLATE, own / "default.nk")
        o = self.pub.options("ltx_alpha_griptape")
        self.assertEqual((o["templates"], o["template"]), (["default", "_global/default"], "default"))

    def test_the_publish_when_done_a_submit_asks_for_is_checked(self):
        plan = {"wf": self.farm.registry.get("ltx_alpha_griptape"), "show": "bri3", "shot": "305046_0010"}
        self.assertEqual(self.farm.publish_preview(plan, {"dry_run": True}),
                         {"request": {"show": "bri3", "shot": "305046_0010", "kind": None, "step": "ai",
                                      "template": "_global/default", "description": "Auto Publish", "dry_run": True}})
        self.assertIn("isn't one of the studio's", self.farm.publish_preview(plan, {"step": "nope"})["why"])

    def test_the_fal_definitions_still_opt_out(self):
        """Only the Griptape definition publishes for now: the fal.ai pilot's say publish: false."""
        for name in ("nano_banana2_edit_fal", "kling_o3_pro_edit_fal"):
            self.assertIn("isn't published", self.pub.options(name)["why"])

    # As in test_publish: publishing runs on the Linux manager, through a POSIX shell (publish.shell).
    @unittest.skipIf(os.name == "nt", "publishing runs on the Linux manager (a POSIX shell)")
    def test_a_finished_job_is_dispatched_to_daiquiri(self):
        jid = str(uuid.uuid4())
        job = self.store.insert({
            "id": jid, "workflow": "ltx_alpha_griptape", "user": "jdoe", "name": "305046_0010", "status": "done",
            "priority": 0, "params": {}, "prompt": {}, "created_at": time.time(), "finished_at": time.time(),
            "info": {"show": "bri3", "shot": "305046_0010", "input": {"farm_path": PLATE, "first": 1001, "last": 1050,
                                                                       "kind": "exr"}, "input_posix": PLATE,
                     "inputs": {}},
            "outputs": {"frame_pattern_posix": OUT, "first": 1001, "last": 1050, "frames": 50}})
        rec = self.pub.start_publish(job["id"], {"description": "A matte"}, "jdoe", wait=True)
        self.assertEqual(rec["state"], "dispatched", rec.get("error"))
        self.assertEqual(rec["frames"], "1001-1050")
        [call] = [json.loads(line) for line in self.calls.read_text().splitlines()]
        self.assertEqual((call[0], call[call.index("--step") + 1], call[call.index("--entities") + 1]),
                         ("update_and_render_nuke", "ai", "305046_0010"))


class TheStandIn(Tmp):
    def test_it_answers_where_gateway_yaml_sends_griptape(self):
        gw = self.tmp / "gateway.yaml"

        def write(url, **keys):
            gw.write_text(yaml.safe_dump({"name": "gw", "gateway": {"enabled": True, "providers": {
                "griptape": {"url": url, "keys": {"requests": "keys/griptape_cloud.key", **keys}}}}}),
                encoding="utf-8")
        write("http://127.0.0.1:8199")
        port, key = mock_gt.from_gateway(str(gw))
        self.assertEqual((port, Path(key)), (8199, self.tmp.resolve() / "keys" / "griptape_cloud.key"))
        for url in ("", "https://cloud.griptape.ai", "http://10.1.2.3:8199"):
            write(url)
            with self.assertRaisesRegex(SystemExit, "doesn't send Griptape Cloud's jobs to a stand-in on this machine"):
                mock_gt.from_gateway(str(gw))

    def test_it_is_stricter_than_the_proxy(self):
        mock = mock_gt.MockGriptape(KEY, BASE)
        headers = {"authorization": f"Bearer {KEY}"}
        url = BASE + "/api/proxy/v2/models/ltx:video-alpha-gen"
        extra = json.dumps({"video_uri": "https://a/b.mp4", "x": 1}).encode()
        status, _, body = mock.respond("POST", url, headers, extra)
        self.assertEqual(status, 422)                                       # a field its model doesn't know
        self.assertIn("extra field not allowed", body.decode())
        status, _, _ = mock.respond("POST", url, {}, b"{}")
        self.assertEqual(status, 401)
        status, _, _ = mock.respond("POST", BASE + "/api/proxy/v2/models/nope", headers, b"{}")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
