"""The Griptape Cloud image definitions (decision 0211), each run end to end through the manager, the
gateway agent and the stand-in (tools/mock_griptape.py): what the job sends, what it writes, what it
costs, and that no input is ever in what a run records. Nothing here ever reaches Griptape Cloud.

    python -m unittest tests.test_griptape_images -v
"""

import json
import unittest
from pathlib import Path

try:
    from PIL import Image
except ImportError:
    Image = None

try:
    from comfyfarm.definitions import Definition
    from comfyfarm.runners.api import griptape as G
    from tests.test_griptape import Agent, GatewayHarness, REPO
except ImportError:   # pragma: no cover
    Agent = None
    GatewayHarness = unittest.TestCase

PROMPT = "a red cube on white"
# definition -> (what a job is given beyond its output folder, the proxy's model id, what it writes)
T2I = {
    "nano_banana_pro_griptape": ({"prompt": PROMPT}, "gemini-3-pro-image", "jpg"),
    "gpt_image_griptape": ({"prompt": PROMPT, "quality": "low"}, "gpt-image-2.6-sunburst", "png"),
    "seedream_griptape": ({"prompt": PROMPT}, "seedream-4-5-251128", "jpg"),
}
EDIT = {
    "nano_banana_pro_edit_griptape": ({"prompt": "make it blue"}, "gemini-3-pro-image", "jpg"),
    "gpt_image_edit_griptape": ({"prompt": "make it blue", "quality": "low"}, "gpt-image-2.6-sunburst", "png"),
    "seedream_edit_griptape": ({"prompt": "make it blue"}, "seedream-4-5-251128", "jpg"),
    "topaz_enhance_griptape": ({"scale_percent": 200}, "topaz-enhance", "png"),
    "topaz_matte_griptape": ({}, "topaz-matting", "png"),
}
ALL = {**T2I, **EDIT}


@unittest.skipIf(Agent is None or Image is None, "the gateway needs httpx and Pillow")
class TheShippedImageDefinitions(GatewayHarness):
    DEFINITIONS = tuple(ALL)

    def plate(self) -> str:
        folder = self.tmp / "shows" / "clip"
        folder.mkdir(exist_ok=True)
        Image.new("RGB", (64, 36), (90, 40, 90)).save(folder / "plate.1001.png")
        Image.new("RGB", (32, 18), (20, 40, 190)).save(folder / "ref.1001.png")
        return f"{self.root}/shows/clip/plate.%04d.png 1001"

    def run_definition(self, name: str, **more) -> dict:
        extra = dict(ALL[name][0], **more)
        values = {"output_path": f"{self.root}/shows/out", **extra}
        if name in EDIT:
            values["input"] = self.plate()
        g = self.gateway()
        jid = self.farm.submit(name, values, "ann", show="rnd")["id"]
        self.beat(g)
        return self.ended(jid)

    def test_every_definition_has_nothing_wrong_and_is_in_the_griptape_menu(self):
        from comfyfarm import catalog as C
        cat = C.current()
        for name in ALL:
            with self.subTest(definition=name):
                wf = Definition(REPO / "workflows" / name)
                self.assertEqual((wf.problems, G.check(wf)), ([], []))
                self.assertEqual(wf.provider, "griptape")
                self.assertEqual(cat.problems(wf.task, "griptape", "api", True), [])
                self.assertEqual(wf.models[0]["licence"], "griptape-cloud")
                self.assertFalse(wf.cost["provider_price"])             # placeholders until Rodeo's rates are known
                self.assertEqual(wf.api["endpoint"], wf.models[0]["file"])
                self.assertTrue(wf.tag.startswith("gt"), wf.tag)          # file names say where a result came from

    def test_every_definition_runs_end_to_end(self):
        for name, (_, model, ext) in ALL.items():
            with self.subTest(definition=name):
                self.mock.generations.clear()
                self.mock.calls.clear()
                j = self.run_definition(name)
                out = j["outputs"]
                self.assertEqual(out["frames"], 1)
                frame = Path(out["frame_pattern"] % out["first"])
                self.assertTrue(frame.is_file(), sorted(p.name for p in frame.parent.iterdir()))
                self.assertTrue(frame.name.endswith(f".{ext}"), frame.name)
                self.assertEqual(frame.read_bytes()[:2], b"\xff\xd8" if ext == "jpg" else b"\x89P")
                (gen,) = self.mock.generations.values()
                self.assertEqual(gen["model"], model)
                self.assertIsNone(gen["direct"])                            # the proxy hosts it: artifacts, not links
                self.assertEqual(j["gpu"], "gateway")

    def test_what_is_sent_is_what_was_asked(self):
        self.run_definition("nano_banana_pro_griptape", aspect_ratio="21:9", image_size="2K", use_google_search=True)
        (gen,) = self.mock.generations.values()
        body = gen["body"]
        self.assertEqual(body["generationConfig"]["imageConfig"], {"aspectRatio": "21:9", "imageSize": "2K"})
        self.assertEqual(body["tools"], [{"google_search": {}}])
        self.assertEqual(body["contents"][0]["parts"][0]["text"], f"Generate the following image(s): {PROMPT}")

    def test_an_edit_sends_the_input_and_its_references_in_order(self):
        folder = self.tmp / "shows" / "clip"
        values = {"reference": f"{self.root}/shows/clip/ref.%04d.png 1001"}
        self.plate()
        self.mock.generations.clear()
        j = self.run_definition("gpt_image_edit_griptape", **values)
        (gen,) = self.mock.generations.values()
        self.assertEqual(len(gen["body"]["images"]), 2)
        self.assertTrue(all(i["image_url"].startswith("data:image/png;base64,") for i in gen["body"]["images"]))
        self.assertEqual(j["status"], "done")
        self.assertTrue(folder.is_dir())

    def test_a_size_a_model_doesnt_take_fails_the_job_before_anything_is_sent(self):
        g = self.gateway()
        values = {"prompt": PROMPT, "output_path": f"{self.root}/shows/out", "size": "1K"}   # 4.5 takes 2K and 4K
        jid = self.farm.submit("seedream_griptape", values, "ann", show="rnd")["id"]
        self.beat(g)
        j = self.ended(jid, "failed")
        self.assertIn("size 1K isn't one this model takes", j["error"])
        self.assertEqual(self.mock.generations, {})
        self.assertEqual([c for c in self.mock.calls if c["method"] == "POST"], [])

    def test_the_estimate_follows_the_definitions_price_and_its_factor(self):
        j = self.run_definition("nano_banana_pro_griptape", image_size="4K")
        spend = self.store.spend_of(j["id"])
        self.assertEqual((spend["state"], round(spend["amount"], 4)), ("charged", 0.30))   # $0.15 an image, 4K twice

    def test_no_input_is_ever_in_what_a_run_records(self):
        g = self.gateway()
        self.mock.mode = "slow"                                         # it stays running: its run folder is there
        values = {"input": self.plate(), "prompt": "make it blue", "output_path": f"{self.root}/shows/out"}
        jid = self.farm.submit("seedream_edit_griptape", values, "ann", show="rnd")["id"]
        self.beat(g)
        self.until(lambda: self.job(jid)["status"] == "running", "running")
        run = next((self.tmp / "api_runs").iterdir())
        for path in run.rglob("*.json"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("base64", text, path.name)
        request = json.loads((run / "request.json").read_text(encoding="utf-8"))
        self.assertIn(G.PLACEHOLDER, json.dumps(request["body"]))
        self.assertEqual(request["body"]["model"], "seedream-4-5-251128")
        for said in self.said:
            self.assertNotIn("base64", said)
        self.assertNotIn("base64", json.dumps(self.store.get(jid), default=str))
        (gen,) = self.mock.generations.values()
        self.assertTrue(gen["body"]["image"][0].startswith("data:image/png;base64,"))   # but it reached Griptape


if __name__ == "__main__":
    unittest.main()
