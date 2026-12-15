"""Model transfers, task controls and provider credentials."""

import asyncio
import json
import re
import threading
from concurrent.futures import Future

from ..transfers.extraction import preferred_folders
from .common import endpoint, field, json_body


class UploadBody:
    """Bridge aiohttp's event loop and the bounded transfer workers, one chunk at a time."""

    def __init__(self, request):
        self.loop = asyncio.get_running_loop()
        self.content = request.content
        self.length = request.content_length
        self.response = Future()
        self.lock = threading.Lock()
        self.reader = None
        self.stopped = False

    def receive(self, stream, progress):
        received = 0
        while True:
            with self.lock:
                if self.stopped:
                    raise ValueError("Upload stopped.")
                self.reader = asyncio.run_coroutine_threadsafe(
                    self.content.read(1024 * 1024), self.loop
                )
            chunk = self.reader.result()
            if not chunk:
                break
            stream.write(chunk)
            received += len(chunk)
            progress(received, self.length)
        if self.length is not None and received != self.length:
            raise ValueError("The upload is incomplete. Select the file again.")
        progress(received, received)

    def stop(self):
        with self.lock:
            self.stopped = True
            if self.reader:
                self.reader.cancel()

    def respond(self, task):
        if not self.response.done():
            self.response.set_result(task)


async def upload(request, service, *, media=None):
    if request.content_type != "application/octet-stream":
        raise ValueError("Select the file to upload.")
    query = request.query
    root, path = field(query, "root"), field(query, "path", "")
    kind = "upload" if media else field(query, "kind")
    task_id = field(query, "id", "")
    if task_id and not re.fullmatch(r"[0-9a-f]{32}", task_id):
        raise ValueError("Use a valid request format.")
    body = UploadBody(request)
    if kind == "upload":
        name = field(query, "name")

        def start():
            storage = media(request) if media else None
            return service().transfers.upload(
                root, path, name, body, task_id, storage=storage
            )

    elif kind == "install":
        try:
            core = json.loads(field(query, "core", "[]"))
            preferred = preferred_folders(
                json.loads(field(query, "preferred_subdirectories", "[]"))
            )
        except ValueError as exc:
            raise ValueError("The model file requirement is invalid.") from exc

        def start():
            return service().transfers.install(
                root, path, core, body=body, task_id=task_id, preferred=preferred
            )

    else:
        raise ValueError("Use a valid request format.")

    created = None
    try:
        created = await asyncio.to_thread(start)
        result = asyncio.wrap_future(body.response)
        # A queued upload has no reader to observe an abandoned connection.
        # Only watch until a worker takes over or stop returns a final result.
        while body.reader is None and not result.done():
            if body.content.exception() is not None:
                await asyncio.to_thread(
                    service().transfers.disconnect, created["id"], body
                )
                break
            await asyncio.wait([result], timeout=0.5)
        task = await asyncio.shield(result)
    except asyncio.CancelledError:
        body.stop()
        if created:
            await asyncio.to_thread(service().transfers.disconnect, created["id"], body)
        raise
    if task["status"] == "stopped":
        raise ValueError("Upload stopped.")
    if task["status"] == "failed":
        raise ValueError(task["error"])
    return {"ok": True, "task": task}


def register(routes, service):
    @routes.get("/studio-manager/transfers")
    @endpoint
    async def transfers(request):
        return {"tasks": await asyncio.to_thread(lambda: service().transfers.list())}

    @routes.get("/studio-manager/transfers/{task_id}")
    @endpoint
    async def detail(request):
        key = request.match_info["task_id"]
        return {"task": await asyncio.to_thread(lambda: service().transfers.get(key))}

    @routes.post("/studio-manager/transfers")
    @endpoint
    async def create(request):
        if request.content_type == "application/octet-stream":
            return await upload(request, service)
        data = await json_body(request)
        kind = field(data, "kind")
        root, path = field(data, "root"), field(data, "path", "")
        if kind == "download":
            args = (
                field(data, "url"),
                root,
                path,
                field(data, "name", ""),
                field(data, "sha256", ""),
            )
            task = await asyncio.to_thread(
                lambda: service().transfers.download(
                    *args, anonymous=data.get("anonymous", False)
                )
            )
        elif kind == "install":
            sources = {
                key: field(data, key)
                for key in ("url", "public_path", "subdirectory", "sha256")
                if key in data
            }
            for key in ("files", "hashes", "size_bytes", "anonymous"):
                if key in data:
                    sources[key] = data[key]
            preferred = preferred_folders(data.get("preferred_subdirectories", []))
            task = await asyncio.to_thread(
                lambda: service().transfers.install(
                    root, path, data.get("core", []), **sources, preferred=preferred
                )
            )
        else:
            raise ValueError("Use a valid request format.")
        return {"task": task}

    @routes.post("/studio-manager/transfers/{task_id}/{action:stop|retry|discard}")
    @endpoint
    async def control(request):
        key = request.match_info["task_id"]
        action = request.match_info["action"]
        result = await asyncio.to_thread(
            lambda: getattr(service().transfers, action)(key)
        )
        if action == "discard":
            return {"ok": True, "storage_cleaned": result}
        return {"task": result}

    @routes.get("/studio-manager/settings")
    @endpoint
    async def settings(request):
        return await asyncio.to_thread(lambda: service().settings.status())

    @routes.post("/studio-manager/settings")
    @endpoint
    async def update_settings(request):
        changes = await json_body(request)
        return await asyncio.to_thread(lambda: service().settings.update(changes))
