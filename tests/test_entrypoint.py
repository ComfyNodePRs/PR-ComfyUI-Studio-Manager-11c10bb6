"""Load the installed package layout with lightweight ComfyUI service doubles."""

import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aiohttp import web


class EntrypointTests(unittest.TestCase):
    def test_load_registers_nodes_routes_and_job_hooks(self):
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location(root.name, root / "__init__.py")
        plugin = importlib.util.module_from_spec(spec)
        jobs = SimpleNamespace(_extract_job_metadata=lambda extra: (None, None))
        instance = SimpleNamespace(
            routes=web.RouteTableDef(), add_on_prompt_handler=Mock()
        )
        server = SimpleNamespace(
            PromptServer=SimpleNamespace(instance=instance), get_job=Mock()
        )
        host = {
            root.name: plugin,
            "comfy_execution": SimpleNamespace(jobs=jobs),
            "folder_paths": SimpleNamespace(__file__=str(root / "folder_paths.py")),
            "nodes": SimpleNamespace(NODE_CLASS_MAPPINGS={}),
            "server": server,
        }
        with patch.dict(sys.modules, host):
            spec.loader.exec_module(plugin)
            self.assertEqual(
                set(plugin.NODE_CLASS_MAPPINGS),
                {
                    "StudioH3Clip",
                    "StudioH3Transition",
                    "StudioH3Guides",
                    "StudioH3Finish",
                    "StudioH3Remake",
                    "StudioQwenTTS",
                    "StudioQwenClone",
                    "StudioQwenDesign",
                    "StudioVoxTTS",
                    "StudioVoxClone",
                    "StudioVoxDesign",
                    "StudioBreezeTTS",
                    "StudioBreezeClone",
                    "StudioBreezeDesign",
                },
            )
            self.assertTrue((root / plugin.WEB_DIRECTORY / "studio.js").is_file())
            self.assertIn(
                "/studio-manager/voice-package", {r.path for r in instance.routes}
            )
            instance.add_on_prompt_handler.assert_called_once()
            metadata = {"extra_pnginfo": {"studio_workflow_id": "tts/qwen3-tts"}}
            self.assertEqual(
                jobs._extract_job_metadata(metadata), (None, "tts/qwen3-tts")
            )
