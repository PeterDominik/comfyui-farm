"""The Griptape Cloud models beyond LTX alpha generation (decision 0216): each model's body as the
stand-in (tools/mock_griptape.py, stricter than the proxy) accepts it, how an input travels (inside
the request, never into what a run records), what is refused before anything is sent, the one route
the files come back by (the generation's artifacts, streamed from the proxy with the key), and what a
definition for them is checked against. Nothing here ever reaches Griptape Cloud.

    python -m unittest tests.test_griptape_models -v
"""

import asyncio
import json
import unittest
from pathlib import Path

try:
    from PIL import Image
except ImportError:
    Image = None

try:
    import httpx  # noqa: F401
    from comfyfarm.runners.api import ApiError
    from comfyfarm.runners.api import griptape as G
    from comfyfarm.runners.api import griptape_models as M
    from tests.test_api_runner import Tmp
    from tests.test_griptape import BASE, KEY, definition, mock_gt
except ImportError:   # pragma: no cover
    G = None
    Tmp = unittest.TestCase

PROMPT = "a red cube on white"


@unittest.skipIf(G is None, "the gateway needs httpx")
class ModelCase(Tmp):
    """Every model through the adapter and the stand-in, end to end: the helpers."""

    def setUp(self):
        super().setUp()
        self.mock = mock_gt.MockGriptape(KEY, BASE)

    def adapter(self):
        return G.Adapter({"requests": KEY}, url=BASE, transport=self.mock.transport())

    def picture(self, name="in.png", size=(64, 48), fmt="PNG") -> str:
        path = self.tmp / name
        Image.new("RGB", size, (30, 120, 200)).save(path, fmt)
        return str(path)

    async def run_job(self, api: dict, values: dict, files: dict, kinds: dict | None = None):
        """What the API runner does for a job: upload, body, submit, status, result, outputs, download."""
        a = self.adapter()
        urls = {}
        for param, paths in files.items():
            urls[param] = [await a.upload(p, "image/png" if p.endswith(".png") else "image/jpeg") for p in paths]
        body = a.body(api, values, urls)
        req = await a.submit(api["endpoint"], body)
        st = await a.status(req)
        result = await a.result(req)
        outs = a.outputs(result)
        dests = []
        for i, url in enumerate(outs):
            dest = str(self.tmp / f"out{i}")
            await a.download(url, dest)
            dests.append(dest)
        await a.close()
        return body, req, st, result, outs, dests

    def sent(self, req: dict) -> dict:
        return self.mock.generations[req["id"]]["body"]


@unittest.skipIf(G is None, "the gateway needs httpx")
class ModelBodies(ModelCase):
    """The image models."""

    @unittest.skipIf(Image is None, "needs PIL")
    def test_gemini_with_reference_images(self):
        api = {"endpoint": "google/gemini-image", "upload": {"refs": "image"},
               "send": {"prompt": "prompt", "ratio": "aspect_ratio", "size": "image_size"},
               "fixed": {"model": "gemini-3.1-flash-image"}}
        body, req, st, result, outs, dests = asyncio.run(self.run_job(
            api, {"prompt": PROMPT, "ratio": "1:1", "size": "512"}, {"refs": [self.picture(), self.picture("b.png")]}))
        self.assertEqual(body["model"], "gemini-3.1-flash-image")
        self.assertEqual(st["state"], "done")
        parts = self.sent(req)["contents"][0]["parts"]
        self.assertEqual(len(parts), 3)                                   # the prompt and two images, inline
        self.assertEqual(parts[1]["inlineData"]["mimeType"], "image/png")
        self.assertFalse(parts[1]["inlineData"]["data"].startswith("data:"))
        self.assertEqual(Path(dests[0]).read_bytes()[:2], b"\xff\xd8")     # Gemini's picture is a JPEG
        # What the run records holds placeholders, never an image.
        self.assertNotIn("base64", json.dumps(body))
        self.assertEqual(json.dumps(body).count(G.PLACEHOLDER), 4)         # a type and the data, twice

    def test_gemini_without_images_and_with_search(self):
        api = {"endpoint": "google/gemini-image", "upload": {}, "send": {"prompt": "prompt"},
               "fixed": {"model": "gemini-3-pro-image", "use_google_search": True}}
        body, req, st, result, outs, dests = asyncio.run(self.run_job(api, {"prompt": PROMPT}, {}))
        self.assertEqual(self.sent(req)["tools"], [{"google_search": {}}])
        self.assertEqual(self.sent(req)["generationConfig"]["imageConfig"], {"aspectRatio": "16:9", "imageSize": "1K"})
        self.assertEqual(len(outs), 1)

    @unittest.skipIf(Image is None, "needs PIL")
    def test_gpt_image_edit_sends_the_image_inline(self):
        api = {"endpoint": "openai/gpt-image", "upload": {"input": "image"},
               "send": {"prompt": "prompt"}, "fixed": {"model": "gpt-image-2.5-flare", "quality": "low"}}
        body, req, st, result, outs, dests = asyncio.run(self.run_job(api, {"prompt": "blue"},
                                                                      {"input": [self.picture()]}))
        sent = self.sent(req)
        self.assertTrue(sent["images"][0]["image_url"].startswith("data:image/png;base64,"))
        self.assertEqual((sent["size"], sent["n"], sent["output_format"]), ("1024x1024", 1, "png"))
        self.assertNotIn("output_compression", sent)                       # only for jpeg and webp
        self.assertEqual(Path(dests[0]).read_bytes()[:4], b"\x89PNG")

    def test_gpt_image_jpeg_takes_a_compression_and_the_new_models_a_complexity(self):
        api = {"endpoint": "openai/gpt-image", "upload": {}, "send": {"prompt": "prompt"},
               "fixed": {"model": "gpt-image-2.6-flare", "output_format": "jpeg", "complexity": "high"}}
        body, req, st, result, outs, dests = asyncio.run(self.run_job(api, {"prompt": PROMPT}, {}))
        sent = self.sent(req)
        self.assertEqual((sent["output_compression"], sent["complexity"]), (80, "high"))
        self.assertEqual(Path(dests[0]).read_bytes()[:2], b"\xff\xd8")
        old = dict(api, fixed={"model": "gpt-image-2.5-flare", "complexity": "high"})
        _, req, *_ = asyncio.run(self.run_job(old, {"prompt": PROMPT}, {}))
        self.assertNotIn("complexity", self.sent(req))                     # 2.6 only

    def test_seedream_always_asks_for_one_image_and_pro_has_no_sequential_fields(self):
        for model, size in (("seedream-4-5-251128", "2K"), ("seedream-5-0-260128", "2K"),
                            ("dola-seedream-5-0-pro-260628", "1K")):
            api = {"endpoint": "bytedance/seedream", "upload": {}, "send": {"prompt": "prompt"},
                   "fixed": {"model": model, "size": size}}
            _, req, st, result, outs, dests = asyncio.run(self.run_job(api, {"prompt": PROMPT}, {}))
            sent = self.sent(req)
            if model.startswith("dola"):
                self.assertNotIn("sequential_image_generation", sent)
            else:
                self.assertEqual(sent["sequential_image_generation_options"], {"max_images": 1})
            self.assertEqual((sent["watermark"], sent["response_format"]), (False, "url"))
            self.assertEqual(("output_format" in sent), model != "seedream-4-5-251128")
            self.assertEqual(len(outs), 1)

    def test_seedream_refuses_a_size_its_model_doesnt_take_before_anything_is_sent(self):
        api = {"endpoint": "bytedance/seedream", "upload": {}, "send": {"prompt": "prompt"},
               "fixed": {"model": "seedream-4-5-251128", "size": "1K"}}
        with self.assertRaises(ApiError) as e:
            asyncio.run(self.run_job(api, {"prompt": PROMPT}, {}))
        self.assertEqual(e.exception.kind, "refused")
        self.assertIn("size 1K isn't one this model takes", str(e.exception))
        self.assertEqual(self.mock.calls, [])                              # nothing was sent: it costs nothing

    @unittest.skipIf(Image is None, "needs PIL")
    def test_topaz_enhance_works_out_both_dimensions_from_the_source(self):
        api = {"endpoint": "topaz/enhance", "upload": {"input": "image"},
               "send": {"scale": "scale_percent", "format": "output_format"}, "fixed": {"model": "Standard V2"}}
        _, req, st, result, outs, dests = asyncio.run(self.run_job(
            api, {"scale": 250, "format": "png"}, {"input": [self.picture(size=(64, 48))]}))
        sent = self.sent(req)
        self.assertEqual((sent["output_width"], sent["output_height"], sent["crop_to_fill"]), (160, 120, False))
        self.assertTrue(sent["image"].startswith("data:image/png;base64,"))
        self.assertEqual(Path(dests[0]).read_bytes()[:4], b"\x89PNG")

    @unittest.skipIf(Image is None, "needs PIL")
    def test_topaz_enhance_refuses_a_size_past_topazs_range(self):
        api = {"endpoint": "topaz/enhance", "upload": {"input": "image"}, "send": {"scale": "scale_percent"},
               "fixed": {"model": "Standard V2"}}
        with self.assertRaises(ApiError) as e:
            asyncio.run(self.run_job(api, {"scale": 100000}, {"input": [self.picture(size=(640, 480))]}))
        self.assertIn("out of Topaz's range", str(e.exception))
        self.assertEqual(self.mock.calls, [])

    @unittest.skipIf(Image is None, "needs PIL")
    def test_topaz_matting_has_no_resize_fields(self):
        api = {"endpoint": "topaz/matting", "upload": {"input": "image"}, "send": {"mode": "mode"}, "fixed": {}}
        _, req, st, result, outs, dests = asyncio.run(self.run_job(api, {"mode": "alpha"},
                                                                   {"input": [self.picture()]}))
        sent = self.sent(req)
        self.assertEqual((sent["model"], sent["mode"], sent["output_format"]), ("Object", "alpha", "png"))
        self.assertNotIn("output_width", sent)

    @unittest.skipIf(Image is None, "needs PIL")
    def test_too_many_inputs_are_refused(self):
        api = {"endpoint": "topaz/matting", "upload": {"input": "image"}, "send": {}, "fixed": {}}
        with self.assertRaises(ApiError) as e:
            asyncio.run(self.run_job(api, {}, {"input": [self.picture(), self.picture("b.png")]}))
        self.assertIn("takes 1 image input", str(e.exception))

    def test_a_model_the_stand_in_doesnt_like_is_refused_by_it(self):
        """The stand-in is stricter than the proxy: a field Seedream's model hasn't is a 422."""
        a = self.adapter()

        async def go():
            await a.submit("bytedance/seedream", {"model": "seedream-4-5-251128",
                                                  "payload": {"model": "seedream-4-5-251128", "prompt": "x",
                                                              "size": "2K", "response_format": "url",
                                                              "watermark": False, "bogus": 1}})
        with self.assertRaises(ApiError) as e:
            asyncio.run(go())
        self.assertIn("extra field not allowed", str(e.exception))


@unittest.skipIf(G is None, "the gateway needs httpx")
@unittest.skipIf(Image is None, "needs PIL")
class VideoBodies(ModelCase):
    """The video models: Seedance and Kling."""

    def make(self, endpoint: str, fixed: dict, values: dict, files: dict | None = None):
        """A job at `endpoint`: `files` is how many pictures go in each input field (a param of its name)."""
        files = files or {}
        api = {"endpoint": endpoint, "upload": {name: name for name in files}, "send": {"prompt": "prompt"},
               "fixed": fixed}
        paths = {name: [self.picture(f"{name}{i}.png") for i in range(count)] for name, count in files.items()}
        return asyncio.run(self.run_job(api, values, paths))

    def test_seedance_text_only_and_the_video_comes_back_as_one_mp4(self):
        body, req, st, result, outs, dests = self.make(
            "bytedance/seedance-2", {"model": "dreamina-seedance-2-0-mini-260615", "resolution": "480p",
                                     "duration": 4}, {"prompt": PROMPT})
        sent = self.sent(req)
        self.assertEqual(body["model"], "dreamina-seedance-2-0-mini-260615")
        self.assertEqual((sent["content"], sent["generate_audio"], sent["ratio"]),
                         ([{"type": "text", "text": PROMPT}], False, "adaptive"))
        self.assertEqual(result["takes"], "video")
        self.assertEqual(len(outs), 1)
        self.assertEqual(Path(dests[0]).read_bytes()[4:8], b"ftyp")

    def test_seedance_frames_and_references_go_in_their_roles_in_order(self):
        _, req, *_ = self.make("bytedance/seedance-2", {"model": "dreamina-seedance-2-0-260128", "duration": 5},
                               {"prompt": PROMPT}, {"first_frame": 1, "last_frame": 1})
        roles = [i.get("role") for i in self.sent(req)["content"]]
        self.assertEqual(roles, [None, "first_frame", "last_frame"])
        _, req, *_ = self.make("bytedance/seedance-2", {"model": "dreamina-seedance-2-0-260128", "duration": 5},
                               {"prompt": PROMPT}, {"reference_image": 3})
        self.assertEqual([i.get("role") for i in self.sent(req)["content"]], [None] + ["reference_image"] * 3)

    def test_seedance_refuses_before_sending_what_a_model_doesnt_take(self):
        base = {"duration": 5}
        cases = [
            ({"model": "dreamina-seedance-2-0-fast-260128", "resolution": "1080p", **base}, None, "resolution 1080p"),
            ({"model": "dreamina-seedance-2-0-260128", "duration": 3}, None, "duration 3"),
            ({"model": "dreamina-seedance-2-0-260128", **base}, {"first_frame": 1, "reference_image": 1},
             "one or the other"),
            ({"model": "dreamina-seedance-2-0-260128", **base}, {"reference_image": 10}, "takes 9 reference_image"),
        ]
        for fixed, files, why in cases:
            with self.subTest(why=why):
                with self.assertRaises(ApiError) as e:
                    self.make("bytedance/seedance-2", fixed, {"prompt": PROMPT}, files)
                self.assertIn(why, str(e.exception))
        self.assertEqual(self.mock.calls, [])

    def test_seedance_25_sends_its_fixed_fields_and_marks_references(self):
        _, req, *_ = self.make("bytedance/seedance-2-5", {"duration": 4, "resolution": "480p"}, {"prompt": PROMPT})
        sent = self.sent(req)
        self.assertEqual((sent["output_format"], sent["watermark"], sent["return_last_frame"]), ("mp4", False, False))
        self.assertNotIn("omni_reference_task_type", sent)
        _, req, *_ = self.make("bytedance/seedance-2-5", {"duration": 4}, {"prompt": PROMPT},
                               {"reference_image": 2})
        self.assertEqual(self.sent(req)["omni_reference_task_type"], "reference")
        self.assertEqual(self.sent(req)["model"], "dreamina-seedance-2-5-260628")
        with self.assertRaises(ApiError) as e:                 # a frame is read at the frame's own shape
            self.make("bytedance/seedance-2-5", {"duration": 4, "ratio": "16:9"}, {"prompt": PROMPT},
                      {"first_frame": 1})
        self.assertIn("ratio is adaptive", str(e.exception))

    def test_kling_omni_puts_references_then_the_start_and_end_frames_as_base64_alone(self):
        body, req, *_ = self.make("kling/omni", {"model_name": "kling-v3-omni", "mode": "std", "duration": 3},
                                  {"prompt": PROMPT}, {"first_frame": 1, "end_frame": 1})
        self.assertEqual(body["model"], "kling-v3-omni:omnivideo")
        images = self.sent(req)["image_list"]
        self.assertEqual([i.get("type") for i in images], ["first_frame", "end_frame"])
        self.assertFalse(images[0]["image_url"].startswith("data:"))
        _, req, *_ = self.make("kling/omni", {"model_name": "kling-v3-omni", "mode": "pro", "duration": 5},
                               {"prompt": PROMPT}, {"reference_image": 2, "first_frame": 1})
        self.assertEqual([i.get("type") for i in self.sent(req)["image_list"]], [None, None, "first_frame"])

    def test_kling_omni_refuses_what_it_doesnt_take(self):
        cases = [
            ({"model_name": "kling-video-o1", "mode": "std", "duration": 7}, None, "duration 7"),
            ({"model_name": "kling-v3-omni", "mode": "std", "duration": 20}, None, "3 to 15"),
            ({"model_name": "kling-v3-omni", "mode": "std", "duration": 5}, {"end_frame": 1}, "needs a start frame"),
            ({"model_name": "kling-v3-omni", "mode": "std", "duration": 5},
             {"first_frame": 1, "end_frame": 1, "reference_image": 1}, "only the start and end frames"),
        ]
        for fixed, files, why in cases:
            with self.subTest(why=why):
                with self.assertRaises(ApiError) as e:
                    self.make("kling/omni", fixed, {"prompt": PROMPT}, files)
                self.assertIn(why, str(e.exception))
        self.assertEqual(self.mock.calls, [])

    def test_kling_4_has_its_own_shape_and_flash_has_no_end_frame(self):
        body, req, *_ = self.make("kling/kling-4", {"model": "kling-4.0-flash", "resolution": "720p", "duration": 3},
                                  {"prompt": PROMPT}, {"first_frame": 1, "reference_image": 2})
        self.assertEqual(body["model"], "kling-4.0-flash:omnivideo")
        sent = self.sent(req)
        self.assertEqual([c["type"] for c in sent["contents"]], ["prompt", "first_frame", "refer_image", "refer_image"])
        self.assertEqual([c.get("id") for c in sent["contents"][1:]], ["first_frame", "image_1", "image_2"])
        self.assertEqual(sent["settings"], {"resolution": "720p", "duration": 3, "aspect_ratio": "16:9",
                                            "audio": "native"})
        with self.assertRaises(ApiError) as e:
            self.make("kling/kling-4", {"model": "kling-4.0-flash", "resolution": "720p", "duration": 3},
                      {"prompt": PROMPT}, {"last_frame": 1})
        self.assertIn("no end frame", str(e.exception))
        with self.assertRaises(ApiError) as e:
            self.make("kling/kling-4", {"model": "kling-4.0-flash", "resolution": "1080p", "duration": 3},
                      {"prompt": PROMPT})
        self.assertIn("resolution 1080p", str(e.exception))

    def test_a_video_definition_is_checked_for_what_it_writes(self):
        text = TheChecks.TEXT.replace("google/gemini-image", "bytedance/seedance-2-5")
        text = text.replace("upload: {input: image}", "upload: {}").replace(
            "send: {prompt: prompt, size: image_size}", "send: {prompt: prompt}").replace(
            "fixed: {model: gemini-3.1-flash-image}", "fixed: {}")
        text = text.replace("writes:\n  frames: {ext: jpg}", "writes:\n  frames: {ext: png, video: true}")
        self.assertEqual(G.check(definition(self.tmp / "ok", text)), [])
        as_images = text.replace("frames: {ext: png, video: true}", "frames: {ext: png}")
        self.assertIn("the video is written as a movie", " ".join(G.check(definition(self.tmp / "no", as_images))))


@unittest.skipIf(G is None, "the gateway needs httpx")
class TheOutputRoute(Tmp):
    """Files come back as the generation's artifacts, streamed from the proxy with the key."""

    def setUp(self):
        super().setUp()
        self.mock = mock_gt.MockGriptape(KEY, BASE)

    def test_the_artifacts_are_listed_and_streamed_with_the_key_and_the_result_is_never_asked_for(self):
        async def go():
            a = G.Adapter({"requests": KEY}, url=BASE, transport=self.mock.transport())
            body = {"model": "topaz-matting", "payload": {
                "model": "Object", "output_format": "png", "mode": "alpha",
                "image": "data:image/png;base64," + "AAAA"}}
            req = await a.submit("topaz/matting", body)
            result = await a.result(req)
            self.assertEqual(result["takes"], "image")
            self.assertEqual([x["kind"] for x in result["artifacts"]], ["image"])
            urls = a.outputs(result)
            self.assertTrue(urls[0].endswith(f"/generations/{req['id']}/artifacts/0"))
            dest = str(self.tmp / "m.png")
            await a.download(urls[0], dest)
            self.assertEqual(Path(dest).read_bytes()[:4], b"\x89PNG")
            await a.close()
        asyncio.run(go())
        paths = [c["path"].split("/v2/")[-1] for c in self.mock.calls]
        self.assertFalse(any(p.endswith("/result") for p in paths))        # the model's own answer isn't read
        streamed = [c for c in self.mock.calls if "/artifacts/0" in c["path"]]
        self.assertTrue(streamed and all(c["keyed"] for c in streamed))    # the proxy's route takes the key
        self.assertNotIn("direct", [c["direct"] for c in self.mock.calls if c["direct"]])
        submit = [c for c in self.mock.calls if c["method"] == "POST"][0]
        self.assertIsNone(submit["direct"])                                # not asked to skip hosting

    def test_only_the_models_own_kind_of_artifact_is_taken(self):
        result = {"takes": "video", "artifacts": [{"index": 0, "kind": "archive", "url": "u0"},
                                                  {"index": 1, "kind": "video", "url": "u1"},
                                                  {"index": 2, "kind": "video", "url": "u2"}]}
        self.assertEqual(G.Adapter.outputs(result), ["u1"])                # one video
        images = {"takes": "image", "artifacts": [{"index": 0, "kind": "image", "url": "a"},
                                                  {"index": 1, "kind": "image", "url": "b"}]}
        self.assertEqual(G.Adapter.outputs(images), ["a", "b"])            # every image

    def test_the_key_goes_only_to_the_proxys_own_host(self):
        """A route shaped like the proxy's on another host is fetched without the key."""
        async def go():
            a = G.Adapter({"requests": KEY}, url=BASE, transport=self.mock.transport())
            with self.assertRaises(ApiError):                              # the stand-in refuses what has no key
                await a.download("http://127.0.0.1:9/api/proxy/v2/generations/abc12345-1/artifacts/0",
                                 str(self.tmp / "x"))
            await a.close()
        asyncio.run(go())
        self.assertEqual([c["keyed"] for c in self.mock.calls], [False])

    def test_a_live_adapter_takes_nothing_from_an_address_that_isnt_griptapes(self):
        async def go():
            a = G.Adapter({"requests": KEY}, live=True, transport=self.mock.transport())
            for url in ("http://cloud.griptape.ai/api/proxy/v2/generations/abc12345-1/artifacts/0",
                        "https://evil.example/api/proxy/v2/generations/abc12345-1/artifacts/0",
                        "https://gtcazureservicesaprod.blob.core.windows.net/x/0.png"):
                with self.assertRaises(ApiError):
                    await a.download(url, str(self.tmp / "x"))
            await a.close()
        asyncio.run(go())
        self.assertEqual(self.mock.calls, [])


@unittest.skipIf(G is None, "the gateway needs httpx")
class TheChecks(Tmp):
    """A definition is checked against the model it names, when it loads."""

    TEXT = """\
id: gemini_test
label: Gemini test
description: For the tests.
tag: gem
task: image-edit
provider: griptape
class: interactive
limits: {max_minutes: 10}
models: [{file: google/gemini-image, licence: griptape-cloud}]
cost: {unit: image, price: 0.1, provider_price: false, quantity: 1}
publish: false
shotgrid: false
params:
  input:
    type: input
    takes: images
    label: References
  prompt:
    type: text
    label: Prompt
    required: true
  size:
    type: choice
    label: Size
    choices: ["512", "1K", "2K", "4K"]
    default: "1K"
  output_path:
    type: output_folder
    label: Output folder
writes:
  frames: {ext: jpg}
runner:
  type: api
  endpoint: google/gemini-image
  upload: {input: image}
  send: {prompt: prompt, size: image_size}
  fixed: {model: gemini-3.1-flash-image}
"""

    def problems(self, text: str):
        return G.check(definition(self.tmp / "d", text))

    def test_a_good_definition_has_nothing_wrong(self):
        self.assertEqual(self.problems(self.TEXT), [])

    def test_what_is_wrong_is_said(self):
        got = " ".join(self.problems(self.TEXT.replace("send: {prompt: prompt, size: image_size}",
                                                        "send: {prompt: prompt, size: image_sise}")))
        self.assertIn("has no field image_sise", got)
        got = " ".join(self.problems(self.TEXT.replace("fixed: {model: gemini-3.1-flash-image}",
                                                        "fixed: {model: gemini-9}")))
        self.assertIn("doesn't take 'gemini-9'", got)
        got = " ".join(self.problems(self.TEXT.replace("fixed: {model: gemini-3.1-flash-image}", "fixed: {}")))
        self.assertIn("needs model", got)
        got = " ".join(self.problems(self.TEXT.replace("upload: {input: image}", "upload: {input: pictures}")))
        self.assertIn("has no input pictures", got)
        got = " ".join(self.problems(self.TEXT.replace("takes: images", "takes: video")))
        self.assertIn("needs takes: image or images", got)
        got = " ".join(self.problems(self.TEXT.replace("frames: {ext: jpg}", "frames: {ext: exr}")))
        self.assertIn("png, jpg or webp", got)

    def test_a_choice_the_model_doesnt_take_is_said(self):
        got = " ".join(self.problems(self.TEXT.replace('choices: ["512", "1K", "2K", "4K"]',
                                                        'choices: ["512", "1K", "8K"]')))
        self.assertIn("doesn't take '8K'", got)

    def test_an_image_model_cannot_write_a_movie(self):
        got = " ".join(self.problems(self.TEXT.replace("frames: {ext: jpg}", "movie: {ext: mp4}")))
        self.assertIn("makes images", got)

    def test_every_model_has_what_a_definition_needs_to_check_it(self):
        for name, model in M.MODELS.items():
            self.assertTrue(callable(model.assemble) and callable(model.proxy), name)
            self.assertTrue(set(model.needs) <= set(model.uploads), name)
            self.assertTrue(set(model.required) <= set(model.fields), name)
            self.assertIn(model.takes, ("image", "video", "archive", "model_3d"), name)


@unittest.skipIf(Image is None, "needs PIL")
class TheImageSize(Tmp):
    def test_png_jpeg_and_webp_headers_are_read(self):
        for name, fmt in (("a.png", "PNG"), ("a.jpg", "JPEG"), ("a.webp", "WEBP")):
            path = self.tmp / name
            Image.new("RGB", (123, 77), (9, 9, 9)).save(path, fmt)
            self.assertEqual(M.image_size(str(path)), (123, 77), name)
        lossless = self.tmp / "l.webp"
        Image.new("RGB", (50, 31), (9, 9, 9)).save(lossless, "WEBP", lossless=True)
        self.assertEqual(M.image_size(str(lossless)), (50, 31))

    def test_something_else_has_no_size(self):
        path = self.tmp / "x.bin"
        path.write_bytes(b"not an image at all, but long enough to read a header from")
        self.assertIsNone(M.image_size(str(path)))
        self.assertIsNone(M.image_size(str(self.tmp / "missing.png")))


class TheLayering(unittest.TestCase):
    def test_the_models_import_nothing_but_the_standard_library_and_the_api_error(self):
        import ast
        tree = ast.parse((Path(__file__).resolve().parent.parent / "comfyfarm" / "runners" / "api"
                          / "griptape_models.py").read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                imported.add(("." * node.level) + (node.module or ""))
            elif isinstance(node, ast.Import):
                imported.update(a.name for a in node.names)
        self.assertEqual(imported - {"__future__", "os", "struct", "dataclasses", "typing"}, {"."})


if __name__ == "__main__":
    unittest.main()
