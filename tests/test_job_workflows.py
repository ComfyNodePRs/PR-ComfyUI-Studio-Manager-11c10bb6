import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from studio_manager.jobs.metadata import register_job_metadata
from studio_manager.jobs.workflows import register_job_workflows


def definition(outputs, inputs):
    return SimpleNamespace(RETURN_TYPES=outputs, INPUT_TYPES=lambda: {"required": inputs})


class JobMetadataTests(unittest.TestCase):
    def test_job_metadata_preserves_editor_workflows_and_api_prompts(self):
        def read_metadata(extra):
            return extra.get("create_time"), extra.get("extra_pnginfo", {}).get("workflow", {}).get("id")

        jobs = SimpleNamespace(_extract_job_metadata=read_metadata)
        register_job_metadata(jobs)
        info = {"studio_workflow_id": "i2i/qwen-image-2.1@int8_convrot"}
        extra = {"create_time": 123, "extra_pnginfo": info}
        self.assertEqual(jobs._extract_job_metadata(extra), (123, info["studio_workflow_id"]))
        self.assertNotIn("workflow", info)
        info["workflow"] = {"id": "editor-workflow"}
        self.assertEqual(jobs._extract_job_metadata(extra), (123, "editor-workflow"))
        self.assertEqual(jobs._extract_job_metadata({}), (None, None))


class JobWorkflowTests(unittest.TestCase):
    def setUp(self):
        hook = Mock()
        self.server = SimpleNamespace(
            PromptServer=SimpleNamespace(instance=SimpleNamespace(add_on_prompt_handler=hook)),
            get_job=lambda job_id, running, queued, history: dict(history.get(job_id, {}).get("detail", {}), id=job_id),
        )
        register_job_workflows(self.server, {
            "Source": definition(("IMAGE", "INT"), {"seed": ("INT",), "scale": ("FLOAT",)}),
            "Save": definition((), {"width": ("INT",), "image": ("IMAGE",)}),
        })
        self.attach = hook.call_args.args[0]
        self.prompt = {
            "export": {"class_type": "Save", "inputs": {"width": ["1", 1], "image": ["1", 0]}},
            "1": {"class_type": "Source", "inputs": {"scale": 0.5, "seed": 42}},
        }
        self.job_id = "0bca02dc-7c55-462c-bfd6-d9010f956911"
        self.info = {"studio_workflow_id": "i2v/example"}
        self.extra = {"extra_pnginfo": self.info, "client_id": "browser"}
        self.item = (1, self.job_id, self.prompt, self.extra, ["export"])

    def test_submit_and_open_active_and_pending_jobs(self):
        body = self.attach({"prompt_id": self.job_id, "prompt": self.prompt, "extra_data": self.extra})
        workflow = self.info["workflow"]
        self.assertEqual(body["workflow_metadata"]["workflow_id"], workflow["id"])
        target, source = workflow["nodes"]
        self.assertEqual(source["widgets_values"], [42, "fixed", 0.5])
        self.assertLess(source["pos"][0], target["pos"][0])
        self.assertEqual(workflow["links"], [[1, 1, 1, "export", 0, "INT"], [2, 1, 0, "export", 1, "IMAGE"]])
        self.assertEqual(source["outputs"][1]["links"], [1])
        self.assertEqual(target["inputs"][1]["link"], 2)
        for running, queued in (([self.item], []), ([], [self.item])):
            detail = self.server.get_job(self.job_id, running, queued, {})
            self.assertEqual(detail["workflow"]["extra_data"], {"extra_pnginfo": {"workflow": workflow}})

    def test_open_retained_job_without_changing_history(self):
        container = {"prompt": self.prompt, "extra_data": self.extra}
        history = {self.job_id: {"prompt": self.item, "detail": {"workflow": container}}}
        detail = self.server.get_job(self.job_id, [], [], history)["workflow"]
        self.assertEqual(len(detail["extra_data"]["extra_pnginfo"]["workflow"]["nodes"]), 2)
        self.assertNotIn("workflow", self.info)
        self.assertEqual(detail["extra_data"]["client_id"], "browser")

    def test_native_workflow_is_preserved(self):
        self.info.clear()
        self.info["workflow"] = {"id": self.job_id, "nodes": []}
        body = {"prompt_id": self.job_id, "prompt": self.prompt, "extra_data": self.extra}
        self.attach(body)
        self.assertNotIn("workflow_metadata", body)
        self.assertEqual(self.info["workflow"]["nodes"], [])
        self.assertNotIn("workflow", self.server.get_job(self.job_id, [self.item], [], {}))
