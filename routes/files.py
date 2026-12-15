"""Browse, change and upload files in the model library and media folders."""

import asyncio

from aiohttp import web

from ..storage.media import MediaFolder
from .common import endpoint, field, json_body
from .transfers import upload


def register(routes, service, folder_paths):
    @routes.get("/studio-manager/roots")
    @endpoint
    async def roots(request):
        return {"roots": await asyncio.to_thread(lambda: service().library.roots())}

    @routes.get("/studio-manager/files")
    @endpoint
    async def files(request):
        root = field(request.query, "root")
        path = field(request.query, "path", "")

        def listing():
            library = service().library
            return {
                "entries": library.list(root, path),
                "writable": library.is_writable(root, path),
            }

        return await asyncio.to_thread(listing)

    @routes.post("/studio-manager/files/{action:mkdir|rename|move|link|delete}")
    @endpoint
    async def change_file(request):
        data = await json_body(request)
        action = request.match_info["action"]
        args = [field(data, "root"), field(data, "path")]
        if action in ("move", "link"):
            args.extend([field(data, "dest_root"), field(data, "dest_path")])
        if action in ("mkdir", "rename"):
            args.append(field(data, "name"))
        elif action == "link":
            args.append(field(data, "name", "") or None)
        await asyncio.to_thread(lambda: getattr(service().library, action)(*args))
        return {"ok": True}

    def media(request):
        return MediaFolder(folder_paths, service().library, request.match_info["area"])

    @routes.get("/studio-manager/media/{area:input|output}/root")
    @endpoint
    async def media_root(request):
        return {"root": (await asyncio.to_thread(media, request)).root}

    @routes.get("/studio-manager/media/{area:input|output}/list")
    @endpoint
    async def media_list(request):
        root = field(request.query, "root")
        folder = field(request.query, "folder", "")
        q = field(request.query, "q", "")
        folders_only = request.query.get("folders_only") == "true"
        return {
            "entries": await asyncio.to_thread(
                lambda: media(request).entries(root, folder=folder, q=q, folders_only=folders_only)
            )
        }

    @routes.get("/studio-manager/media/{area:input|output}/file")
    @endpoint
    async def media_file(request):
        root, path = field(request.query, "root"), field(request.query, "path")
        source = await asyncio.to_thread(lambda: media(request).file(root, path))
        return web.FileResponse(
            source,
            headers={
                "Content-Type": "application/octet-stream",
                "Content-Disposition": "attachment",
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
            },
        )

    @routes.post("/studio-manager/media/{area:input|output}/{action:rename|delete}")
    @endpoint
    async def media_change(request):
        data = await json_body(request)
        name = field(data, "name") if request.match_info["action"] == "rename" else None
        root, path = field(data, "root"), field(data, "path")
        await asyncio.to_thread(lambda: media(request).change(root, path, name))
        return {"ok": True}

    @routes.post("/studio-manager/media/{area:input}/upload")
    @endpoint
    async def upload_media(request):
        return await upload(request, service, media=media)
