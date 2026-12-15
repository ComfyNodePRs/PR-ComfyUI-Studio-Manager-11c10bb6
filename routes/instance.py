"""Instance location, policy, active sessions and job progress."""

import sys
from pathlib import Path

from .common import endpoint


def _scene():
    for directory, scene in (
        ("/.autodl/MiniMax", "autodl-app"),
        ("/root/autodl-tmp", "autodl-container"),
    ):
        try:
            if Path(directory).is_dir():
                return scene
        except PermissionError:
            # A non-root process may not be able to traverse /root.
            continue
    return "standard"


def register(routes, folder_paths):
    # The data directory can be moved independently with --base-directory.
    directory = str(Path(folder_paths.__file__).resolve().parent)

    @routes.get("/studio-manager/instance")
    @endpoint
    async def instance(request):
        result = {"scene": _scene(), "directory": directory}
        # Read only the running Manager's policy. Never import or start it here.
        core = sys.modules.get("comfyui_manager.glob.manager_core")
        if core is not None and hasattr(core, "get_config"):
            config = core.get_config()
            result["manager"] = {
                key: config.get(key) for key in ("network_mode", "security_level")
            }
        return result

    @routes.get("/studio-manager/active-client")
    @endpoint
    async def active_client(request):
        from server import PromptServer

        # ComfyUI reinserts a session at the end of sockets when it reconnects.
        sockets = PromptServer.instance.sockets
        latest = next(
            (sid for sid in reversed(sockets) if not sockets[sid].closed), None
        )
        return {"client_id": latest}

    @routes.get("/studio-manager/progress/{prompt_id}")
    @endpoint
    async def progress(request):
        from comfy_execution.progress import NodeState, get_progress_state

        registry = get_progress_state()
        if registry.prompt_id == request.match_info["prompt_id"]:
            for entry in reversed(tuple(registry.nodes.values())):
                node = entry.copy()
                if node["state"] == NodeState.Running and (
                    node["max"] > 1 or node["value"] > 0
                ):
                    return {"value": node["value"], "max": node["max"]}
        return {}
