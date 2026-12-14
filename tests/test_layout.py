"""The package's layering, checked by importing modules with everything they mustn't
need made unimportable:

- fileio uses the standard library only, so the farm's own ComfyUI nodes can import it
  in ComfyUI's Python (no pydantic, yaml or web stack there).
- the manager's farm and desk don't need the agent or the web stack, so the set and
  agent tests run without them and a remote agent can replace the in-process one.
- the agent doesn't need the manager or its web server: a worker machine runs the agent
  alone, talking to the manager over HTTP.
- the agent doesn't need a backend: it runs jobs through a runner (runners/base.py), and
  only the ComfyUI runner knows ComfyUI's client, its websocket and its environment.
- the manager doesn't need a runner: it reads a definition's head (definitions.py), and
  how a ComfyUI workflow wires its graph is runners/comfyui_workflow.py (phase 2's gate).
- an artifact handler (comfyfarm/artifacts) serves both sides, so it needs neither the
  manager, the agent, a runner nor the web stack: what it needs comes in a context.
- the API runner (runners/api, the gateway's) needs nothing of ComfyUI: the gateway has no
  ComfyUI and no GPU, and its adapters speak to outside providers with httpx alone.
- the placeholder's lookup (comfyfarm/publish/resolver.py) is copied into the farm's graphs and
  runs in a show's Python: the standard library only, and nothing of the farm.
- the geometry adapters (comfyfarm/adapters) serve an artifact handler, so their farm half
  needs neither side of the farm; their scripts run in the `geo` environment with `python -I`
  and import nothing of the farm.
"""

import ast
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FILEIO = ["errors", "paths", "tools", "media", "ocio", "inputs", "naming", "textures", "convert", "outputs", "scratch",
          "farmnodes", "wire", "stamp"]
WEB = ["fastapi", "starlette", "uvicorn", "httpx", "websockets"]


def import_without(modules: list[str], blocked: list[str]) -> subprocess.CompletedProcess:
    code = textwrap.dedent(f"""
        import importlib, importlib.abc, sys
        BLOCKED = {blocked!r}

        def blocked(name):
            return any(name == b or name.startswith(b + ".") for b in BLOCKED)

        class Block(importlib.abc.MetaPathFinder):
            def find_spec(self, name, path=None, target=None):
                if blocked(name):
                    raise ImportError("blocked: " + name)

        sys.meta_path.insert(0, Block())
        for m in {modules!r}:
            importlib.import_module(m)
        leaked = sorted(n for n in sys.modules if blocked(n))
        assert not leaked, leaked
    """)
    return subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True)


class LayoutTests(unittest.TestCase):
    def test_fileio_needs_only_the_standard_library(self):
        r = import_without([f"comfyfarm.fileio.{m}" for m in FILEIO],
                           ["pydantic", "yaml", "numpy", "PIL", "OpenImageIO", "PyOpenColorIO", *WEB])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_manager_farm_needs_neither_the_agent_nor_the_web_stack(self):
        r = import_without(["comfyfarm.manager.farm", "comfyfarm.protocol"], WEB)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = import_without(["comfyfarm.manager.farm"], ["comfyfarm.agent"])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_desk_needs_no_web_stack(self):
        r = import_without(["comfyfarm.manager.desk"], WEB)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = import_without(["comfyfarm.manager.desk"], ["comfyfarm.agent"])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_agent_needs_neither_the_manager_nor_its_web_server(self):
        r = import_without(["comfyfarm.agent.agent", "comfyfarm.agent.link"],
                           ["comfyfarm.manager", "fastapi", "starlette", "uvicorn"])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_agent_needs_no_backend(self):
        """Phase 1's gate (docs/plan.md): ComfyUI is behind the runner seam."""
        comfyui = ["comfyfarm.runners.comfyui", "comfyfarm.runners.comfy", "comfyfarm.comfyenv",
                   "comfyfarm.agent.launch", "comfyfarm.runners.comfyui_workflow", "comfyfarm.loaders", "httpx",
                   "websockets"]
        r = import_without(["comfyfarm.agent.agent", "comfyfarm.runners", "comfyfarm.runners.base"], comfyui)
        self.assertEqual(r.returncode, 0, r.stderr)
        tree = ast.parse((REPO / "comfyfarm/agent/agent.py").read_text(encoding="utf-8"))
        imported = {(n.module or "") + "." + a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
                    for a in n.names} | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        self.assertEqual(sorted(i for i in imported if any(w in i.lower() for w in ("comfy", "httpx", "websocket"))), [])

    def test_the_manager_builds_and_checks_no_graph(self):
        """Phase 2 (docs/plan.md, decisions 0013 and 0014): the machine that runs a job builds its
        graph and says what it can run. The manager's code calls none of the workflow's
        ComfyUI-facing methods and reads no node definitions."""
        graph_side = {"build", "build_from", "check_object_info", "expected_nodes", "fit_to_options", "template"}
        for name in ("farm", "desk", "app", "db"):
            source = (REPO / "comfyfarm/manager" / f"{name}.py").read_text(encoding="utf-8")
            used = {n.attr for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Attribute)}
            # app.py builds ShotGrid's menu with shotgrid.menu.build: a module's function, not a workflow's.
            used -= {"build"} if name == "app" and "SM.build(" in source else set()
            with self.subTest(module=name):
                self.assertEqual(sorted(used & graph_side), [])
                self.assertNotIn("object_info", source)

    def test_the_manager_needs_no_runner_and_no_comfyui_environment(self):
        """Phase 2: what a machine's ComfyUI is like is the agent's to read and compare."""
        blocked = ["comfyfarm.comfyenv", "comfyfarm.runners", "comfyfarm.agent", "httpx", "websockets"]
        r = import_without(["comfyfarm.manager.farm", "comfyfarm.manager.desk"], blocked)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_manager_imports_nothing_comfyui_specific(self):
        """Phase 2's gate (docs/plan.md, decision 0021): the manager plans and checks jobs with a
        definition's head. ComfyUI's loaders, the graph's wiring and building it are the
        runner's, on the machine that runs the job."""
        comfyui = ["comfyfarm.runners", "comfyfarm.loaders", "comfyfarm.comfyenv", "comfyfarm.agent", "httpx",
                   "websockets"]
        r = import_without(["comfyfarm.definitions", "comfyfarm.manager.farm", "comfyfarm.manager.desk",
                            "comfyfarm.manager.db", "comfyfarm.manager.share", "comfyfarm.publish.publisher",
                            "comfyfarm.shotgrid.menu", "comfyfarm.shotgrid.menusync"], comfyui)
        self.assertEqual(r.returncode, 0, r.stderr)
        # app.py needs the web stack, which a test run may not have: its own imports, read. It
        # imports the agent only for standalone (manager and agents in one process).
        tree = ast.parse((REPO / "comfyfarm/manager/app.py").read_text(encoding="utf-8"))
        imported = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        self.assertEqual(sorted(m for m in imported if m.lstrip(".").split(".")[0] in
                                ("runners", "loaders", "comfyenv", "workflows")), [])

    def test_artifact_handlers_need_neither_side_of_the_farm(self):
        """Decision 0034: the manager plans with them and the agent collects with them."""
        from comfyfarm import artifacts
        modules = ["comfyfarm.artifacts", *(f"comfyfarm.artifacts.{h.kind}" for h in artifacts.handlers())]
        r = import_without(modules, ["comfyfarm.manager", "comfyfarm.agent", "comfyfarm.runners", "comfyfarm.comfyenv",
                                     *WEB])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_catalogue_needs_neither_side_of_the_farm(self):
        """Decision 0054: definitions.py checks each definition's place in the menus against
        it, on the manager and on every machine."""
        r = import_without(["comfyfarm.catalog"], ["comfyfarm.manager", "comfyfarm.agent", "comfyfarm.runners",
                                                   "comfyfarm.comfyenv", "pydantic", *WEB])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_runners_need_neither_the_manager_nor_its_web_server(self):
        r = import_without(["comfyfarm.runners.comfyui", "comfyfarm.runners.process"],
                           ["comfyfarm.manager", "fastapi", "starlette", "uvicorn"])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_process_runner_needs_no_comfyui(self):
        r = import_without(["comfyfarm.runners.process"], ["comfyfarm.runners.comfyui", "comfyfarm.comfyenv",
                                                           "comfyfarm.loaders", "httpx", "websockets"])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_api_runner_needs_no_comfyui(self):
        r = import_without(["comfyfarm.runners.api.runner", "comfyfarm.runners.api.fal"],
                           ["comfyfarm.runners.comfyui", "comfyfarm.runners.comfy", "comfyfarm.comfyenv",
                            "comfyfarm.loaders", "comfyfarm.manager", "websockets", "fastapi", "starlette", "uvicorn"])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_supervisor_needs_only_the_standard_library(self):
        """runners/process_run.py runs with `python -I`, outside the farm's environment (decision 0025)."""
        tree = ast.parse((REPO / "comfyfarm/runners/process_run.py").read_text(encoding="utf-8"))
        imported = {(n.module or "").split(".")[0] if isinstance(n, ast.ImportFrom) else a.name.split(".")[0]
                    for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                    for a in (n.names if isinstance(n, ast.Import) else [n])}
        stdlib = set(sys.stdlib_module_names) | {"__future__"}
        self.assertEqual(sorted(imported - stdlib), [])
        self.assertFalse(any(isinstance(n, ast.ImportFrom) and n.level for n in ast.walk(tree)))

    def test_the_resolver_needs_only_the_standard_library(self):
        """comfyfarm/publish/resolver.py is copied into the farm's graphs (decision 0292) and runs in a show's
        Python: the standard library, and the pipeline's own packages inside the class that calls them."""
        tree = ast.parse((REPO / "comfyfarm/publish/resolver.py").read_text(encoding="utf-8"))
        imported = {(n.module or "").split(".")[0] if isinstance(n, ast.ImportFrom) else a.name.split(".")[0]
                    for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                    for a in (n.names if isinstance(n, ast.Import) else [n])}
        allowed = set(sys.stdlib_module_names) | {"__future__", "pipes", "rdo_context", "rdo_publish_pipeline"}
        self.assertEqual(sorted(imported - allowed), [])
        self.assertFalse(any(isinstance(n, ast.ImportFrom) and n.level for n in ast.walk(tree)))
        top = {a.name.split(".")[0] for n in tree.body if isinstance(n, ast.Import) for a in n.names}
        self.assertFalse(top & {"rdo_context", "rdo_publish_pipeline"}, "the pipeline is imported as it is asked")

    def test_adapters_need_neither_side_of_the_farm(self):
        """Decision 0269: an artifact handler runs them on the agent, and the manager imports the
        handler. The farm's half needs nothing but the environments' own code."""
        r = import_without(["comfyfarm.adapters"], ["comfyfarm.manager", "comfyfarm.agent", "comfyfarm.runners",
                                                    "comfyfarm.comfyenv", "numpy", "pxr", *WEB])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_an_adapter_script_needs_only_its_environment(self):
        """comfyfarm/adapters/*.py but __init__ run with `python -I` in the geo environment: the
        standard library, numpy, usd-core and trimesh, and nothing of the farm."""
        scripts = sorted(f for f in (REPO / "comfyfarm/adapters").glob("*.py") if f.name != "__init__.py")
        self.assertIn("geometry_out.py", [f.name for f in scripts])
        allowed = set(sys.stdlib_module_names) | {"__future__", "numpy", "pxr", "trimesh"}
        for script in scripts:
            tree = ast.parse(script.read_text(encoding="utf-8"))
            imported = {(n.module or "").split(".")[0] if isinstance(n, ast.ImportFrom) else a.name.split(".")[0]
                        for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
                        for a in (n.names if isinstance(n, ast.Import) else [n])}
            with self.subTest(script=script.name):
                self.assertEqual(sorted(imported - allowed), [])
                self.assertFalse(any(isinstance(n, ast.ImportFrom) and n.level for n in ast.walk(tree)))

    def test_example_configs_load_as_they_are(self):
        from comfyfarm.config import load_agent_config, load_config
        cfg = load_config(REPO / "config.example.yaml")
        self.assertEqual(cfg.obsolete_keys, [])
        self.assertEqual(cfg.agents.token, "")
        agent = load_agent_config(REPO / "agent.example.yaml")
        self.assertEqual((agent.comfyui, agent.max_inflight), ("http://127.0.0.1:8188", 2))
        self.assertEqual(agent.base_dir, REPO)
        self.assertFalse(agent.gateway.enabled)
        gateway = load_agent_config(REPO / "gateway.example.yaml")
        self.assertEqual((gateway.gateway.enabled, list(gateway.gateway.providers)), (True, ["fal"]))

    def test_cli_help_needs_no_web_stack(self):
        r = subprocess.run([sys.executable, "-c", textwrap.dedent(f"""
            import importlib.abc, sys
            class Block(importlib.abc.MetaPathFinder):
                def find_spec(self, name, path=None, target=None):
                    if name.split(".")[0] in {WEB!r}:
                        raise ImportError("blocked: " + name)
            sys.meta_path.insert(0, Block())
            sys.argv = ["comfyfarm", "--help"]
            from comfyfarm.cli import main
            main()
        """)], cwd=REPO, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("standalone", r.stdout)


if __name__ == "__main__":
    unittest.main()
