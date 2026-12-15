"""Discover models and create links in the instance's model library."""

import asyncio

from ..speech.models import inspect_package, voice_model_directories
from ..storage.batch_links import batch_links
from ..storage.public_links import link_public_models
from .common import endpoint, field, json_body


def register(routes, service, folder_paths):
    @routes.get("/studio-manager/voice-models")
    @endpoint
    async def voice_models(request):
        return {
            "directories": await asyncio.to_thread(
                voice_model_directories, folder_paths
            )
        }

    @routes.get("/studio-manager/voice-package")
    @endpoint
    async def voice_package(request):
        key = field(request.query, "directory")

        def inspect():
            library = service().library
            with library.lock:
                return inspect_package(folder_paths, library, key)

        return await asyncio.to_thread(inspect)

    @routes.get("/studio-manager/categories")
    @endpoint
    async def categories(request):
        return {
            "categories": await asyncio.to_thread(lambda: service().catalog.categories)
        }

    @routes.get("/studio-manager/catalog/{group}")
    @endpoint
    async def catalog(request):
        group = request.match_info["group"]
        folder = field(request.query, "folder") if "folder" in request.query else None
        q = field(request.query, "q", "")
        folders_only = request.query.get("folders_only") == "true"
        return {
            "entries": await asyncio.to_thread(
                lambda: service().catalog.entries(group, folder=folder, q=q, folders_only=folders_only)
            )
        }

    @routes.post("/studio-manager/public-links")
    @endpoint
    async def public_links(request):
        data = await json_body(request)
        return await asyncio.to_thread(
            lambda: link_public_models(service().library, data.get("files"))
        )

    @routes.post("/studio-manager/symlinks/{action:preview|execute}")
    @endpoint
    async def symlinks(request):
        data = await json_body(request)
        commands = field(data, "commands")
        execute = request.match_info["action"] == "execute"
        return await asyncio.to_thread(
            lambda: batch_links(service().library, commands, execute=execute)
        )
