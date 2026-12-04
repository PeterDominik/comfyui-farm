"""The Griptape Cloud video definitions (decision 0219), each run end to end through the manager, the
gateway agent and the stand-in (tools/mock_griptape.py): what the job sends, the frames it writes
from the video, what it costs, and what is refused before anything is sent. Nothing here ever
reaches Griptape Cloud.

    python -m unittest tests.test_griptape_video -v
"""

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

PROMPT = "a red ball rolls across a wooden floor"
# definition -> (what a job is given beyond its output folder, the proxy's model id, the field its images are in, estimate)
VIDEOS = {
    "seedance2_txt_griptape": ({}, "dreamina-seedance-2-0-260128", None, 1.55),
    "seedance2_i2v_griptape": ({}, "dreamina-seedance-2-0-260128", "first_frame", 1.55),
    "seedance2_refs_griptape": ({"reference_2": "ref"}, "dreamina-seedance-2-0-260128", "reference_image", 1.55),
    "seedance25_txt_griptape": ({}, "dreamina-seedance-2-5-260628", None, 1.75),
    "seedance25_i2v_griptape": ({}, "dreamina-seedance-2-5-260628", "first_frame", 1.75),
    "seedance25_refs_griptape": ({"reference_2": "ref"}, "dreamina-seedance-2-5-260628", "reference_image", 1.75),
    "kling_omni_txt_griptape": ({}, "kling-v3-omni:omnivideo", None, 1.0),
    "kling_omni_i2v_griptape": ({}, "kling-v3-omni:omnivideo", "first_frame", 1.0),
    "kling_omni_refs_griptape": ({"reference_2": "ref"}, "kling-v3-omni:omnivideo", "reference_image", 1.0),
    "kling4_txt_griptape": ({}, "kling-4.0:omnivideo", None, 1.2),
    "kling4_i2v_griptape": ({}, "kling-4.0:omnivideo", "first_frame", 1.2),
    "kling4_refs_griptape": ({"reference_2": "ref"}, "kling-4.0:omnivideo", "reference_image", 1.2),
}


@unittest.skipIf(Agent is None or Image is None, "the gateway needs httpx and Pillow")
class TheShippedVideoDefinitions(GatewayHarness):
    DEFINITIONS = tuple(VIDEOS)

    def plate(self) -> str:
        folder = self.tmp / "shows" / "clip"
        folder.mkdir(exist_ok=True)
        Image.new("RGB", (640, 360), (90, 40, 90)).save(folder / "plate.1001.png")
        Image.new("RGB", (640, 360), (20, 40, 190)).save(folder / "ref.1001.png")
        return f"{self.root}/shows/clip/plate.%04d.png 1001"

    def run_definition(self, name: str, **more) -> dict:
        extra = dict(VIDEOS[name][0], **more)
        values = {"output_path": f"{self.root}/shows/out", "prompt": PROMPT, **extra}
        if "reference_2" in extra:
            values["reference_2"] = f"{self.root}/shows/clip/ref.%04d.png 1001"
        if VIDEOS[name][2] is not None:
            values["input"] = self.plate()
        g = self.gateway()
        jid = self.farm.submit(name, values, "ann", show="rnd")["id"]
        self.beat(g)
        return self.ended(jid)

    def test_every_definition_has_nothing_wrong_and_is_in_the_griptape_menu(self):
        from comfyfarm import catalog as C
        cat = C.current()
        for name in VIDEOS:
            with self.subTest(definition=name):
                wf = Definition(REPO / "workflows" / name)
                self.assertEqual((wf.problems, G.check(wf)), ([], []))
                self.assertEqual((wf.provider, wf.task, wf.frames_ext, wf.frames_from_video), ("griptape", "video", "png",
                                                                                              True))
                self.assertEqual(cat.problems(wf.task, "griptape", "api", True), [])
                self.assertFalse(wf.cost["provider_price"])
                self.assertTrue(wf.tag.startswith("gt"), wf.tag)
                self.assertEqual(wf.cost["quantity"], {"param": "duration"})

    def test_every_definition_runs_end_to_end(self):
        for name, (_, model, field, estimate) in VIDEOS.items():
            with self.subTest(definition=name):
                self.mock.generations.clear()
                j = self.run_definition(name)
                out = j["outputs"]
                self.assertEqual((out["frames"], out["first"]), (24, 1001))     # the stand-in's second of video
                frame = Path(out["frame_pattern"] % 1001)
                self.assertTrue(frame.is_file(), sorted(p.name for p in frame.parent.iterdir()))
                self.assertEqual(frame.read_bytes()[:4], b"\x89PNG")
                (gen,) = self.mock.generations.values()
                self.assertEqual((gen["model"], gen["direct"]), (model, None))
                spend = self.store.spend_of(j["id"])
                self.assertEqual((spend["state"], round(spend["amount"], 4)), ("charged", estimate))

    def test_the_images_go_where_the_model_wants_them(self):
        self.run_definition("seedance2_refs_griptape")
        (gen,) = self.mock.generations.values()
        self.assertEqual([i.get("role") for i in gen["body"]["content"]], [None, "reference_image", "reference_image"])
        self.mock.generations.clear()
        self.run_definition("kling_omni_i2v_griptape")
        (gen,) = self.mock.generations.values()
        self.assertEqual([i["type"] for i in gen["body"]["image_list"]], ["first_frame"])
        self.assertFalse(gen["body"]["image_list"][0]["image_url"].startswith("data:"))

    def test_what_a_model_doesnt_take_fails_the_job_before_anything_is_sent(self):
        g = self.gateway()
        values = {"output_path": f"{self.root}/shows/out", "prompt": PROMPT, "model_name": "kling-video-o1",
                  "duration": "7"}                                           # O1 makes 5 or 10 seconds from a prompt
        jid = self.farm.submit("kling_omni_txt_griptape", values, "ann", show="rnd")["id"]
        self.beat(g)
        j = self.ended(jid, "failed")
        self.assertIn("duration 7", j["error"])
        self.assertEqual(self.mock.generations, {})
        self.assertEqual([c for c in self.mock.calls if c["method"] == "POST"], [])


if __name__ == "__main__":
    unittest.main()
