# SPDX-License-Identifier: GPL-3.0-only
"""ComfyUI entry point for Studio Manager."""
# ruff: noqa: N999 -- ComfyUI loads this extension by its distribution directory name.

import folder_paths
import nodes
import server
from comfy_execution import jobs as comfy_jobs

from .jobs.metadata import register_job_metadata
from .jobs.workflows import register_job_workflows
from .routes import register_routes
from .speech.nodes import NODE_CLASS_MAPPINGS as SPEECH_NODES
from .speech.nodes import NODE_DISPLAY_NAME_MAPPINGS
from .video import NODE_CLASS_MAPPINGS as VIDEO_NODES

WEB_DIRECTORY = "./web"
NODE_CLASS_MAPPINGS = {**VIDEO_NODES, **SPEECH_NODES}

register_routes(server.PromptServer.instance.routes, folder_paths)
register_job_metadata(comfy_jobs)
register_job_workflows(server, nodes.NODE_CLASS_MAPPINGS)

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
