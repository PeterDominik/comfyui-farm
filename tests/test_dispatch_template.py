"""Dispatch template (decision 0317): after a publish by the farm's own graph, a template the pipeline has published
is dispatched for the same shot or asset, the way Batchquiri dispatches a row. What may be asked
(comfyfarm/publish/dispatch_template.py), and the publisher's dispatch of it against test_publish's stand-in
dispatchGraph, which writes down the arguments it was given.

    python -m unittest tests.test_dispatch_template -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from comfyfarm.config import Config
from comfyfarm.definitions import ParamError
from comfyfarm.publish import dispatch as D
from comfyfarm.publish import dispatch_template as DT
from comfyfarm.publish import publisher as PB

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_publish_graph import POSIX, Base, DailyBase  # noqa: E402

COMP = {"graph": "nuke", "step": "comp"}
CFX = {"graph": "houdini", "step": "cfx", "variant": "clothSim"}


class WhatMayBeAsked(unittest.TestCase):
    """A row of Batchquiri's, as the farm takes it: names, numbers and a line of text."""

    def test_a_graph_and_a_step_are_enough(self):
        self.assertEqual(DT.ask(COMP), {
            "graph": "nuke", "step": "comp", "variant": "main", "options": {}, "frame_range": None,
            "description": None, "latest_workfile": False, "disable_daily": False, "chunk_size": None,
            "render_node": None})
        self.assertEqual(DT.said(DT.ask(CFX)), "Houdini cfx/clothSim")
        self.assertEqual(DT.ask({"graph": " Nuke ", "step": "comp", "variant": " "})["variant"], "main")

    def test_what_it_returns_goes_back_in_and_comes_out_the_same(self):
        """A request kept at submit (Publish when done) is checked again when its job is done."""
        full = DT.ask({"graph": "nuke", "step": "comp", "variant": "aiReview", "frame_range": "1001-1010X3",
                       "options": {"burnin": True, "exposure": 0.5, "look": " warm night ", "passes": 3},
                       "description": "  first   pass ", "latest_workfile": True, "disable_daily": True,
                       "chunk_size": 5})
        # a tick as Batchquiri's cell holds one
        self.assertEqual(full["options"], {"burnin": "1.0", "exposure": "0.5", "look": "warm night", "passes": "3"})
        self.assertEqual((full["frame_range"], full["description"]), ("1001-1010x3", "first pass"))
        self.assertEqual(DT.ask(full), full)

    def test_in_as_few_words_as_give_it_back(self):
        """What an Automate's options hold of it (decision 0323): people read them in ShotGrid, and they hold no
        value that isn't one."""
        self.assertEqual(DT.brief(DT.ask(COMP)), {"graph": "nuke", "step": "comp", "variant": "main"})
        full = DT.ask({"graph": "nuke", "step": "comp", "variant": "aiReview", "frame_range": "1001-1010X3",
                       "options": {"burnin": True, "look": " warm night "}, "description": "  first   pass ",
                       "disable_daily": True, "chunk_size": 5})
        self.assertEqual(DT.brief(full), {"graph": "nuke", "step": "comp", "variant": "aiReview",
                                          "options": {"burnin": "1.0", "look": "warm night"},
                                          "frame_range": "1001-1010x3", "description": "first pass",
                                          "disable_daily": True, "chunk_size": 5})
        for asked in (full, DT.ask(COMP), DT.ask(dict(CFX, render_node="/out/mantra1", latest_workfile=True))):
            self.assertEqual(DT.ask(DT.brief(asked)), asked)
            self.assertNotIn(None, DT.brief(asked).values())

    def test_what_is_wrong_is_said(self):
        for bad, why in (
                ("nuke", "takes the graph, the template's step and its variant"),
                ({"step": "comp"}, "pick the graph, nuke or houdini."),
                ({"graph": "maya", "step": "comp"}, "'maya' isn't one"),
                ({"graph": "nuke"}, "pick the step of the template"),
                ({"graph": "nuke", "step": "comp; rm -rf /"}, "isn't a step's name"),
                (dict(COMP, variant="../main"), "isn't a variant's name"),
                (dict(COMP, command="dispatchGraph x"), "has no 'command'"),
                (dict(COMP, options=["burnin"]), "options are the template's own, by name"),
                (dict(COMP, options={"bad name": 1}), "isn't an option's name"),
                (dict(COMP, options={"res.mult": 1}), "isn't an option's name"),      # the list's names are \\w+
                (dict(COMP, options={"look": ["a"]}), "is a tick, a number or a line of text"),
                (dict(COMP, options={"look": "x" * 201}), "value is too long"),
                (dict(COMP, options={"n": float("nan")}), "isn't a number"),
                (dict(COMP, options={"0look": 1}), "isn't an option's name"),
                (dict(COMP, options={f"o{i}": 1 for i in range(65)}), "is more than a template has"),
                (dict(COMP, frame_range="every-3"), "isn't a frame range"),
                (dict(COMP, frame_range="1010-1001"), "ends before it starts"),
                (dict(COMP, frame_range="1001-1010x0"), "steps by nothing"),
                (dict(COMP, description="x" * 501), "description is too long"),
                (dict(COMP, latest_workfile="yes"), "latest_workfile is true or false"),
                (dict(COMP, chunk_size=0), "chunk_size is a number of frames"),
                (dict(COMP, chunk_size=True), "chunk_size is a number of frames"),
                (dict(COMP, render_node="/out/karma1"), "render_node is the Houdini graph's"),
                (dict(CFX, chunk_size=3), "chunk_size is the Nuke graph's"),
                (dict(CFX, disable_daily=True), "disable_daily is the Nuke graph's"),
                (dict(CFX, render_node="/out/$(reboot)"), "isn't a render node's name or path")):
            with self.assertRaises(ValueError, msg=bad) as e:
                DT.ask(bad)
            self.assertIn(why, str(e.exception), bad)
            self.assertTrue(str(e.exception).startswith("Dispatch template"), e.exception)

    def test_an_options_value_is_one_the_list_can_carry(self):
        """name:"value",name:"value" is one argument, split at each `name:`: a value can't hold a colon, nor what
        ends its quotes. A comma and an apostrophe it can, between the quotes."""
        for value in ("a:b", "12:30", 'say "hi"', "a\\b", "two\nlines", "tab\there"):
            with self.assertRaises(ValueError, msg=value) as e:
                DT.ask(dict(COMP, options={"look": value}))
            self.assertIn('which the graph\'s list of options (name:"value",name:"value") can\'t carry',
                          str(e.exception))
        kept = DT.ask(dict(COMP, options={"look": "warm night $HOME; ls", "empty": "", "aovs": "beauty,diffuse",
                                          "note": "it's `fine`"}))["options"]
        self.assertEqual(kept, {"aovs": "beauty,diffuse", "empty": "", "look": "warm night $HOME; ls",
                                "note": "it's `fine`"})                         # quoted when it is sent

    def test_the_frame_range(self):
        frames = (1001, 1005)
        for asked, have, sent in ((None, frames, "1001-1005"), (None, None, None), ("job", frames, "1001-1005"),
                                  ("JOB", (7, 7), "7"), ("none", frames, None), ("", frames, "1001-1005"),
                                  ("full", frames, "full"), ("fml", None, "fml"), ("1001", None, "1001"),
                                  (" 1001-1100 ", frames, "1001-1100"), ("0990-1010x02", None, "990-1010x2")):
            self.assertEqual(DT.frame_range(DT.ask(dict(COMP, frame_range=asked)), have), sent, asked)
        with self.assertRaises(ValueError) as e:        # the job's own frames, of a job that wrote none
            DT.frame_range(DT.ask(dict(CFX, frame_range="job")), None)
        self.assertIn("this job wrote none", str(e.exception))

    def test_the_jobs_own_frames(self):
        """What a range that isn't said starts on, for pictures and for geometry alike."""
        pictures = {"output": "frames", "kind": "frames", "first": 1001, "last": 1005}
        mesh = {"output": "mesh", "kind": "file", "metadata": {"aiFarmOutput": {"output": "mesh"}}}
        cache = {"output": "cache", "kind": "file", "metadata": {"aiFarmOutput": {"first": 1001, "last": 1024}}}
        camera = {"output": "camera", "kind": "file", "metadata": {"aiFarmOutput": {"first": 995, "last": 1010}}}
        wrote = {"frame_pattern_posix": "/x/a.%04d.png", "first": 1001, "last": 1005}
        self.assertEqual(DT.span([pictures, cache]), (1001, 1005))          # the pictures', whatever else there is
        self.assertEqual(DT.span([mesh], wrote), (1001, 1005))              # and when they were left out of the publish
        self.assertEqual(DT.span([mesh, cache, camera]), (995, 1024))       # geometry alone: the frames it holds
        self.assertEqual(DT.span([mesh, cache], {"geometry": {}}), (1001, 1024))
        for none in ([mesh], [], None):                                     # one mesh has no range
            self.assertIsNone(DT.span(none))
        self.assertEqual(DT.span([{"kind": "frames", "first": 7, "last": None}]), (7, 7))

    def test_only_what_was_set_becomes_a_flag(self):
        self.assertEqual(DT.flags(DT.ask(CFX), None), ("", {}))
        text, values = DT.flags(DT.ask(dict(COMP, options={"look": "warm night", "burnin": False}, chunk_size=5,
                                            latest_workfile=True, disable_daily=True)), (1001, 1005))
        # a tick of the graph that is off is never named: dispatchGraph switches one on by its name alone
        self.assertEqual(text, " --frameRange {frame_range} {options_flag} {options} --latest_workfile True "
                               "--disable_daily True --chunkSize {chunk_size}")
        self.assertEqual(values, {"frame_range": "1001-1005", "options_flag": "--exposeParameters",
                                  "options": 'burnin:"0.0",look:"warm night"', "chunk_size": 5})
        text, values = DT.flags(DT.ask(dict(CFX, render_node="/out/karma1", frame_range="none")), (1001, 1005),
                                "--contextOption")
        self.assertEqual((text, values), (" --renderNode {render_node}", {"render_node": "/out/karma1"}))
        self.assertNotIn("False", DT.flags(DT.ask(dict(COMP, latest_workfile=False, disable_daily=False)), None)[0])
        # dispatch.command quotes each value, so the options are one argument whatever they hold
        argv = D.command(["sh", "-c"], "x" + DT.flags(DT.ask(dict(COMP, options={"look": "a b; ls"})), None)[0],
                         DT.flags(DT.ask(dict(COMP, options={"look": "a b; ls"})), None)[1])
        self.assertEqual(argv[-1], "x --exposeParameters 'look:\"a b; ls\"'")

    def test_the_farm_ships_it_switched_off_and_as_a_dry_run(self):
        dc = Config.model_validate({"workers": []}).publish.graph.dispatch_template
        # --exposeParameters: both graphs have it, and the Nuke graph has no --contextOption
        self.assertEqual((dc.enabled, dc.dry_run, dc.options_flag), (False, True, "--exposeParameters"))
        self.assertEqual(dc.graphs, {"nuke": "update_and_render_nuke", "houdini": "update_and_render_houdini"})
        for part in ("dispatchGraph {graph} --step {step} --variant {variant} --description {description}",
                     "--jobApp {app} --entities {shot} --owner {user}"):
            self.assertIn(part, dc.command)
        self.assertNotIn("--workfile", dc.command)          # the graph finds the published template itself


@unittest.skipUnless(POSIX, "the manager dispatches from Linux")
class DispatchBase(DailyBase):
    """A farm whose graph publishes may be followed by a template's dispatch: the pipeline's update_and_render
    graphs, which are the stand-in dispatchGraph here, run where they are asked for (no thread to wait for)."""

    def setUp(self):
        super().setUp()
        dc = self.cfg.publish.graph.dispatch_template
        dc.enabled, dc.dry_run = True, False
        dc.command = (f"CALLS={self.calls} {sys.executable} {self.tmp / 'dispatchGraph.py'} {{graph}} --step {{step}} "
                      f"--variant {{variant}} --description {{description}} --jobApp {{app}} --entities {{shot}} "
                      f"--owner {{user}}")
        self.dc = dc

    def flag(self, call: list[str], name: str):
        return call[call.index(name) + 1] if name in call else None


@unittest.skipUnless(POSIX, "the manager dispatches from Linux")
class TheDispatch(DispatchBase):

    def test_asked_with_the_publish_it_is_dispatched_once_the_publish_is_published(self):
        rec = self.publish(dispatch_template=COMP, description="first pass")
        self.assertEqual(rec["dispatch_template"], {"state": "asked", "asked": DT.ask(COMP), "user": "jdoe"})
        self.assertEqual(len(self.calls_made()), 1)                         # the publish graph, and nothing yet
        done = self.published(rec)
        self.assertEqual(done["state"], "published")
        sent = done["dispatch_template"]
        self.assertEqual((sent["state"], sent["tractor_id"], sent["error"], sent["user"], sent["frame_range"]),
                         ("dispatched", "6501887", None, "jdoe", "1001-1005"))
        # the pipeline's graph for a Nuke template, its step and variant, and no workfile: the graph finds the
        # published template itself. The publish's step is ai; the template's is its own.
        self.assertEqual(self.calls_made()[1], [
            "update_and_render_nuke", "--step", "comp", "--variant", "main", "--description",
            done["work"]["description"], "--jobApp", "Nuke", "--entities", "305046_0010", "--owner", "jdoe",
            "--frameRange", "1001-1005"])
        self.assertTrue(done["work"]["description"].startswith("first pass (AI Farm "))
        self.assertEqual(done["step"], "ai")
        self.assertIn("update_and_render_nuke --step comp --variant main", sent["command"])
        self.assertEqual(PB.summary(done)["dispatch_template"], {
            "state": "dispatched", "tractor_id": "6501887", "title": sent["title"], "error": None, "user": "jdoe",
            "graph": "nuke", "step": "comp", "variant": "main"})

    def test_it_is_off_unless_asked_and_refused_until_enabled(self):
        done = self.published(self.publish())
        self.assertEqual((done["dispatch_template"], len(self.calls_made())), (None, 1))
        self.assertIsNone(PB.summary(done)["dispatch_template"])
        self.assertEqual(self.pub.options("ltx25_alpha_gen")["graph"]["dispatch_template"], ["nuke", "houdini"])
        self.dc.enabled = False
        self.assertEqual(self.pub.options("ltx25_alpha_gen")["graph"]["dispatch_template"], [])
        for ask in (lambda: self.publish(dispatch_template=COMP),
                    lambda: self.pub.ask_dispatch(done["id"], "jdoe", COMP)):
            with self.assertRaises(ParamError) as e:
                ask()
            self.assertIn("publish.graph.dispatch_template.enabled", str(e.exception))
        self.assertEqual(len(self.calls_made()), 1)

    def test_what_the_artist_set_is_sent_and_nothing_else(self):
        ask = dict(COMP, variant="aiReview", options={"burnin": True, "look": "warm night", "exposure": 0.5},
                   frame_range="1001-1100x5", description="slap comp; $(reboot) `id` 'quoted'",
                   latest_workfile=True, disable_daily=True, chunk_size=10)
        done = self.published(self.publish(dispatch_template=ask))
        call = self.calls_made()[1]
        self.assertEqual(call[:5], ["update_and_render_nuke", "--step", "comp", "--variant", "aiReview"])
        # each value is one argument, as it was typed: the shell runs none of it
        self.assertTrue(self.flag(call, "--description").startswith("slap comp; $(reboot) `id` 'quoted' (AI Farm "))
        self.assertEqual(call[call.index("--owner") + 2:], [
            "--frameRange", "1001-1100x5", "--exposeParameters", 'burnin:"1.0",exposure:"0.5",look:"warm night"',
            "--latest_workfile", "True", "--disable_daily", "True", "--chunkSize", "10"])
        sent = done["dispatch_template"]
        self.assertEqual((sent["state"], sent["asked"]["options"]["look"], sent["frame_range"]),
                         ("dispatched", "warm night", "1001-1100x5"))
        self.assertTrue(sent["description"].startswith("slap comp;"))
        # the flag the options go with is the config's: Batchquiri's, the Houdini graph's older name for it
        self.dc.options_flag = "--contextOption"
        self.published(self.publish(dispatch_template=dict(COMP, options={"burnin": False}, frame_range="none")))
        call = self.calls_made()[-1]
        self.assertEqual(call[call.index("--owner") + 2:], ["--contextOption", 'burnin:"0.0"'])

    def test_what_is_wrong_with_an_ask_is_said_before_anything_is_published(self):
        for bad, why in ((dict(COMP, step=""), "pick the step of the template"),
                         (dict(COMP, options={"look": "a:b"}), "can't carry"),
                         ({"graph": "nuke", "step": "comp", "workfile": "/tmp/evil.nk"}, "has no 'workfile'"),
                         ("comp", "takes the graph")):
            with self.assertRaises(ParamError, msg=bad) as e:
                self.publish(dispatch_template=bad)
            self.assertIn(why, str(e.exception))
        self.dc.graphs = {"nuke": "update_and_render_nuke"}         # a farm with no Houdini graph named
        with self.assertRaises(ParamError) as e:
            self.publish(dispatch_template=CFX)
        self.assertIn("the farm has no Houdini graph to dispatch (publish.graph.dispatch_template.graphs",
                      str(e.exception))
        self.assertEqual(self.pub.options("ltx25_alpha_gen")["graph"]["dispatch_template"], ["nuke"])
        self.assertEqual((len(self.calls_made()), self.store.publishes(self.done_job()["id"])), (0, []))

    def test_a_houdini_template_after_a_geometry_publish(self):
        """Geometry starts on the job's own frames too: the ones its files hold. One mesh has none, and then no
        frame range is sent unless one is given, and the graph takes its own."""
        done = self.published(self.publish(self.geo_job(), dispatch_template=dict(CFX, render_node="/out/karma1")))
        sent = done["dispatch_template"]
        self.assertEqual((sent["state"], sent["frame_range"]), ("dispatched", None), sent)
        self.assertEqual(self.calls_made()[1], [
            "update_and_render_houdini", "--step", "cfx", "--variant", "clothSim", "--description",
            done["work"]["description"], "--jobApp", "Houdini", "--entities", "305046_0010", "--owner", "jdoe",
            "--renderNode", "/out/karma1"])
        with self.assertRaises(ParamError) as e:
            self.publish(self.geo_job(), dispatch_template=dict(CFX, frame_range="job"))
        self.assertIn("Dispatch template: A frame range of job is the job's own frames, and this job wrote none",
                      str(e.exception))
        done = self.published(self.publish(self.geo_job(), dispatch_template=dict(CFX, frame_range="fml")))
        self.assertEqual(self.flag(self.calls_made()[-1], "--frameRange"), "fml")
        # a cache holds frames: they are the job's
        moving = self.geo_job(cache={"first": 1001, "last": 1024})
        done = self.published(self.publish(moving, dispatch_template=CFX))
        self.assertEqual((self.flag(self.calls_made()[-1], "--frameRange"), done["dispatch_template"]["frame_range"]),
                         ("1001-1024", "1001-1024"))
        # pictures and geometry in one publish: the pictures' frames
        both = self.geo_job("da3_shot_camera", names=("camera", "mesh"), frames=True)
        self.published(self.publish(both, dispatch_template=CFX))
        self.assertEqual(self.flag(self.calls_made()[-1], "--frameRange"), "1001-1005")
        # and they are the job's when the pictures were left out of the publish
        both = self.geo_job("da3_shot_camera", names=("camera", "mesh"), frames=True)
        left = self.published(self.publish(both, dispatch_template=CFX, outputs={"frames": False}))
        self.assertEqual([o["output"] for o in left["work"]["outputs"]], ["camera", "mesh"])
        self.assertEqual(self.flag(self.calls_made()[-1], "--frameRange"), "1001-1005")

    def test_an_asset_and_a_sequence_are_told_as_a_template_publish_tells_them(self):
        done = self.published(self.publish(dispatch_template=dict(COMP, frame_range="none"), shot="envSchool",
                                           kind="asset"))
        sent = done["dispatch_template"]
        self.assertEqual((sent["state"], sent["tractor_id"]), ("dispatched", "6810001"), sent)
        self.assertEqual(self.calls_made()[1][-5:], ["--entities", "envSchool", "--owner", "jdoe", "--batch-assets"])
        with self.assertRaises(ParamError) as e:                # a sequence, while its flag isn't set
            self.publish(dispatch_template=COMP, shot="305046", kind="sequence")
        self.assertIn("publish.sequence_flag", str(e.exception))
        self.cfg.publish.sequence_flag = "--sequences"
        done = self.published(self.publish(dispatch_template=COMP, shot="305046", kind="sequence"))
        self.assertEqual((done["dispatch_template"]["state"], done["dispatch_template"]["tractor_id"]),
                         ("dispatched", "6900001"))
        call = self.calls_made()[-1]
        self.assertEqual((self.flag(call, "--sequences"), "--entities" in call), ("305046", False))

    def test_asked_after_the_publish_was_seen_and_asked_again(self):
        rec = self.publish()
        with self.assertRaises(PB.PublishError) as e:
            self.pub.ask_dispatch(rec["id"], "asmith", COMP)
        self.assertEqual((e.exception.status, "this publish is not published yet" in str(e.exception)), (409, True))
        self.published(rec)
        self.assertEqual(self.pub.ask_dispatch(rec["id"], "asmith", COMP)["dispatch_template"]["state"], "queued")
        first = self.store.publish(rec["id"])["dispatch_template"]
        self.assertEqual((first["state"], first["user"], first["sent"]), ("dispatched", "asmith", []))
        self.assertEqual(self.flag(self.calls_made()[1], "--owner"), "asmith")      # it is the one's who asked
        # again, with another template: a Tractor job of its own, and the earlier one is kept on the record
        self.pub.ask_dispatch(rec["id"], "jdoe", dict(COMP, variant="aiReview", description="second look"))
        second = self.store.publish(rec["id"])["dispatch_template"]
        self.assertEqual((second["state"], second["asked"]["variant"], len(second["sent"])),
                         ("dispatched", "aiReview", 1))
        self.assertEqual((second["sent"][0]["asked"]["variant"], second["sent"][0]["tractor_id"],
                          second["sent"][0]["user"]), ("main", "6501887", "asmith"))
        self.assertTrue(self.flag(self.calls_made()[2], "--description").startswith("second look (AI Farm "))
        self.assertEqual(len(self.calls_made()), 3)
        with self.assertRaises(PB.PublishError) as e:
            self.pub.ask_dispatch("nosuch", "asmith", COMP)
        self.assertEqual(e.exception.status, 404)
        self.store.update_publish(rec["id"], dispatch_template=dict(second, state="dispatching"))
        with self.assertRaises(PB.PublishError) as e:
            self.pub.ask_dispatch(rec["id"], "asmith", COMP)
        self.assertEqual((e.exception.status, "is being dispatched for this publish already" in str(e.exception)),
                         (409, True))

    def test_the_farms_dry_run_asks_daiquiri_to_read_the_command_and_send_nothing(self):
        self.dc.dry_run = True
        done = self.published(self.publish(dispatch_template=COMP))
        sent = done["dispatch_template"]
        self.assertEqual((sent["state"], sent.get("tractor_id"), sent["error"]), ("dry_run", None, None))
        self.assertIn("305046_0010", sent["title"])             # what dispatchGraph named: it found the shot
        self.assertEqual(self.calls_made()[1][-1], "--dry-run")
        self.assertTrue(sent["command"].endswith("--frameRange 1001-1005 --dry-run"))
        # a dry run isn't one that was dispatched: asked again, nothing is kept as sent before it
        self.pub.ask_dispatch(done["id"], "jdoe", COMP)
        self.assertEqual(self.store.publish(done["id"])["dispatch_template"]["sent"], [])

    def test_a_dry_run_that_names_no_job_found_nothing(self):
        """dispatchGraph ends without an error when no entity has the name, an asset told as a shot too: the dry
        run would have read well and the real dispatch sent nothing."""
        self.dc.dry_run = True
        self.dc.command += " --note nothing-please"
        done = self.published(self.publish(dispatch_template=COMP))
        sent = done["dispatch_template"]
        self.assertEqual((done["state"], sent["state"]), ("published", "failed"), sent)
        self.assertIn("The dry run dispatched nothing: dispatchGraph ended without an error, but its output names "
                      "no job. It does that when it finds nothing called 305046_0010 in bri3.", sent["error"])
        self.assertIn("parameterArgs", sent["output"])

    def test_a_dry_run_of_the_publish_dispatches_none(self):
        rec = self.publish(dispatch_template=COMP, dry_run=True)
        self.assertIsNone(rec["dispatch_template"])
        self.assertIn("Dispatch template was asked for: a dry run of the publish dispatches none.", rec["notes"])
        self.pub.report(rec["id"], ok=True, published=self.said())
        self.assertEqual((self.store.publish(rec["id"])["state"], len(self.calls_made())), ("dry_run", 1))

    def test_a_publish_that_fails_gets_none(self):
        rec = self.publish(dispatch_template=COMP)
        self.pub.report(rec["id"], ok=False, why="IOError: disk full")
        done = self.store.publish(rec["id"])
        self.assertEqual((done["state"], done["dispatch_template"]["state"], done["dispatch_template"]["error"]),
                         ("failed", "failed", "The publish failed, so no template was dispatched."))
        self.assertEqual(len(self.calls_made()), 1)

    def test_a_dispatch_that_fails_is_said_and_the_publish_stays_published(self):
        command = self.dc.command
        for more, why in ((" --note fail-please", "couldn't be dispatched (exit 2): ERROR"),
                          (" --note nothing-please", "wasn't sent to Tractor"),
                          (" --nosuch {nosuch}", "publish.graph.dispatch_template.command uses {nosuch}")):
            self.dc.command = command + more
            done = self.published(self.publish(dispatch_template=COMP))
            self.assertEqual((done["state"], done["dispatch_template"]["state"]), ("published", "failed"))
            self.assertIn(why, done["dispatch_template"]["error"])
            self.assertIsNotNone(done["dispatch_template"]["finished_at"])
        self.dc.command = command                               # and one that failed can be asked for again
        self.pub.ask_dispatch(done["id"], "jdoe", COMP)
        self.assertEqual(self.store.publish(done["id"])["dispatch_template"]["state"], "dispatched")

    def test_not_where_a_nuke_template_publishes(self):
        with self.assertRaises(ParamError) as e:                # a show the Nuke template publishes to
            self.publish(self.done_job(show="xyz"), dispatch_template=COMP)
        self.assertIn("through a Nuke template, which is what is dispatched", str(e.exception))

    def test_what_an_automate_asks_is_checked_before_there_is_a_job(self):
        """Decision 0323: its entity is whichever Version fires it, so what only an entity can say waits for the job."""
        ask = {"step": "comp", "outputs": {"frames": {"tokens": {"name": "alpha"}}},
               "dispatch_template": dict(COMP, options={"burnin": True}, chunk_size=4)}
        self.assertEqual(self.pub.asked_of_graph("ltx25_alpha_gen", ask, "bri3"), {
            "outputs": {"frames": {"tokens": {"name": "alpha"}}}, "problems": [],
            "dispatch_template": {"graph": "nuke", "step": "comp", "variant": "main", "options": {"burnin": "1.0"},
                                  "chunk_size": 4}})
        self.assertEqual(self.pub.asked_of_graph("ltx25_alpha_gen", {"outputs": {"frames": True}}, "bri3"),
                         {"outputs": None, "dispatch_template": None, "problems": []})
        got = self.pub.asked_of_graph("ltx25_alpha_gen", {"outputs": {"nope": False},
                                                          "dispatch_template": {"graph": "nuke"}}, "bri3")
        self.assertEqual((got["outputs"], got["dispatch_template"]), (None, None))
        self.assertEqual(got["problems"], [
            {"field": "outputs", "text": "There is no output 'nope' to publish (frames)."},
            {"field": "dispatch_template", "text": "Dispatch template: pick the step of the template."}])
        [nothing] = self.pub.asked_of_graph("ltx25_alpha_gen", {"outputs": {"frames": False}}, "bri3")["problems"]
        self.assertEqual(nothing, {"field": "outputs", "text": "Its jobs would have nothing to publish: frames left "
                                                               "out, as asked. Keep an output, or don't publish."})
        self.dc.enabled = False
        [off] = self.pub.asked_of_graph("ltx25_alpha_gen", {"dispatch_template": COMP}, "bri3")["problems"]
        self.assertEqual(off["field"], "dispatch_template")
        self.assertIn("publish.graph.dispatch_template.enabled", off["text"])
        # A show a Nuke template publishes to: nothing of the graph's to check. What only the graph publishes
        # (geometry) has no other road there, and says so.
        self.assertIsNone(self.pub.asked_of_graph("ltx25_alpha_gen", {"dispatch_template": COMP}, "xyz"))
        [only] = self.pub.asked_of_graph("nedo_cloth", {}, "xyz")["problems"]
        self.assertEqual(only["field"], "publish")
        self.assertIn("published only by the farm's own publish graph, which publishes to bri3: xyz is not one of "
                      "them.", only["text"])

    def test_publish_when_done_keeps_the_ask(self):
        ask = dict(COMP, options={"burnin": True}, chunk_size=4)
        kept = self.pub.check("ltx25_alpha_gen", {"dispatch_template": ask}, show="bri3", shot="305046_0010")
        self.assertEqual(kept["dispatch_template"], DT.ask(ask))
        self.assertNotIn("dispatch_template", self.pub.check("ltx25_alpha_gen", {}, show="bri3",
                                                             shot="305046_0010"))
        job = self.done_job(publish_request={**kept, "user": "ann"})
        self.pub.publish_requested()
        rec = self.store.publishes(job["id"])[0]
        self.assertEqual((rec["state"], rec["dispatch_template"]),
                         ("dispatched", {"state": "asked", "asked": DT.ask(ask), "user": "ann"}), rec.get("error"))
        done = self.published(rec)
        self.assertEqual(self.flag(self.calls_made()[-1], "--exposeParameters"), 'burnin:"1.0"')
        self.assertEqual(done["dispatch_template"]["user"], "ann")

    def test_a_restart_closes_one_it_interrupted(self):
        first, second, third = (self.published(self.publish()) for _ in range(3))
        self.store.update_publish(first["id"], dispatch_template={"state": "queued", "asked": DT.ask(COMP)})
        self.store.update_publish(second["id"], dispatch_template={"state": "dispatching", "asked": DT.ask(COMP)})
        self.store.update_publish(third["id"], dispatch_template={"state": "dispatched", "tractor_id": "7"})
        self.pub.close_interrupted()
        first, second, third = (self.store.publish(r["id"]) for r in (first, second, third))
        self.assertEqual([r["dispatch_template"]["state"] for r in (first, second, third)],
                         ["failed", "failed", "dispatched"])
        self.assertIn("before it dispatched the template: ask for it again", first["dispatch_template"]["error"])
        self.assertIn("may have reached Tractor", second["dispatch_template"]["error"])
        self.assertEqual([r["state"] for r in (first, second, third)], ["published"] * 3)

    def test_the_forms_are_told_which_workflows_a_template_may_follow(self):
        # The Queue shows a published job's Dispatch template… button by it, the forms their second tick.
        wf = self.farm.registry.get("ltx25_alpha_gen")
        self.assertIs(self.pub.publish_info(wf)["dispatch"], True)
        self.dc.graphs = {"nuke": "", "houdini": ""}                        # no graph named: nothing to dispatch
        self.assertIs(self.pub.publish_info(wf)["dispatch"], False)
        self.dc.graphs = {"houdini": "update_and_render_houdini"}
        self.assertIs(self.pub.publish_info(wf)["dispatch"], True)
        self.cfg.publish.graph.workflows = ["another_workflow"]             # a Nuke template publishes this one
        self.assertIs(self.pub.publish_info(wf)["dispatch"], False)
        self.cfg.publish.graph.workflows = []
        self.dc.enabled = False
        self.assertIs(self.pub.publish_info(wf)["dispatch"], False)

    def test_a_job_list_says_what_a_publish_went_to(self):
        # Dispatch template… on a published job looks the templates up for that shot, asset or sequence.
        rec = self.publish()
        self.assertEqual(PB.summary(self.store.publish(rec["id"]))["kind"], "shot")    # as the farm found it
        self.assertEqual(PB.summary({"id": "p", "kind": "asset", "work": {"context": {"kind": "shot"}}})["kind"],
                         "asset")                                                     # as the form said it
        self.assertIsNone(PB.summary({"id": "p"})["kind"])                            # a Nuke template's publish

    def test_the_raw_daily_is_not_touched(self):
        """Each is its own record: a dispatch asked beside a daily leaves the daily as it was."""
        done = self.published(self.publish(dispatch_template=COMP, daily=True))
        self.assertEqual((done["daily"]["state"], done["dispatch_template"]["state"]), ("dispatched", "dispatched"))
        self.assertNotIn("presentation", done)
        self.assertEqual([c[0] for c in self.calls_made()],
                         [Path(self.cfg.publish.graph.path).as_posix(), "create_daily", "update_and_render_nuke"])


class OverTheApi(Base):
    """POST /api/v1/publishes/{id}/dispatch-template, and `dispatch_template` in a publish's request."""

    def test_asked_with_a_publish_and_on_one_that_is_published(self):
        try:
            from fastapi.testclient import TestClient

            from comfyfarm.manager.app import create_app
        except ImportError:
            self.skipTest("needs the web stack")
        if not POSIX:
            self.skipTest("the manager dispatches from Linux")
        self.store.close()
        app = create_app(self.cfg, local_agents=False)
        self.farm, self.store = app.state.farm, app.state.farm.store
        self.addCleanup(self.store.close)
        self.pub = self.farm.publisher
        client = TestClient(app)
        job = self.done_job()
        rec = client.post(f"/api/v1/jobs/{job['id']}/publish", json={"wait": True, "user": "jdoe"}).json()
        self.assertEqual((rec["state"], rec["dispatch_template"]), ("dispatched", None), rec)
        path = f"/api/v1/publishes/{rec['id']}/dispatch-template"
        refused = client.post(path, json=COMP)
        self.assertEqual(refused.status_code, 400, refused.text)
        self.assertIn("publish.graph.dispatch_template.enabled", refused.text)
        dc = self.cfg.publish.graph.dispatch_template
        dc.enabled = True
        dc.command = (f"CALLS={self.calls} {sys.executable} {self.tmp / 'dispatchGraph.py'} {{graph}} --step {{step}} "
                      f"--variant {{variant}} --description {{description}} --jobApp {{app}} --entities {{shot}} "
                      f"--owner {{user}}")
        refused = client.post(path, json=COMP)
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertIn("this publish is not published yet", refused.text)
        self.assertEqual(client.post(path, json={"graph": "nuke"}).status_code, 422)        # no step
        self.assertEqual(client.post("/api/v1/publishes/nosuch/dispatch-template", json=COMP).status_code, 404)
        work = f"/api/v1/publishes/{rec['id']}/work"
        client.post(work, json={"stage": "publishing"})
        client.post(work, json={"ok": True, "published": [
            {"output": "frames", "type": "render.ai", "name": "ai.main.alpha", "version": 1, "files": 5}]})
        refused = client.post(path, json=dict(COMP, options={"look": "a:b"}))
        self.assertEqual(refused.status_code, 400, refused.text)
        self.assertIn("can't carry", refused.text)
        asked = client.post(path, json=dict(COMP, variant="aiReview", options={"burnin": True}, user="asmith"))
        self.assertEqual(asked.status_code, 201, asked.text)
        self.assertEqual((asked.json()["dispatch_template"]["state"], asked.json()["dispatch_template"]["user"]),
                         ("queued", "asmith"))
        self.pub._pool.shutdown(wait=True)                      # the dispatch, in its worker thread
        sent = client.get(f"/api/v1/jobs/{job['id']}/publishes").json()["publishes"][0]["dispatch_template"]
        self.assertEqual((sent["state"], sent["asked"]["variant"]), ("dry_run", "aiReview"), sent)
        self.assertIn("""--exposeParameters 'burnin:"1.0"' --dry-run""", sent["command"])
        listed = client.get(f"/api/v1/jobs/{job['id']}").json()["publish"]["dispatch_template"]
        self.assertEqual((listed["state"], listed["graph"], listed["step"], listed["variant"]),
                         ("dry_run", "nuke", "comp", "aiReview"))
        # and asked with the publish itself
        asked = client.post(f"/api/v1/jobs/{job['id']}/publish",
                            json={"wait": True, "user": "jdoe", "dispatch_template": CFX})
        self.assertEqual(asked.status_code, 201, asked.text)
        self.assertEqual(asked.json()["dispatch_template"], {"state": "asked", "asked": DT.ask(CFX), "user": "jdoe"})
        refused = client.post(f"/api/v1/jobs/{job['id']}/publish",
                              json={"wait": True, "user": "jdoe", "dispatch_template": {"graph": "maya", "step": "x"}})
        self.assertEqual(refused.status_code, 400, refused.text)
        self.assertIn("pick the graph, nuke or houdini", refused.text)


if __name__ == "__main__":
    unittest.main()
