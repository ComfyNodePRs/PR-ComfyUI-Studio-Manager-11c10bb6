"""Shared request parsing and error responses."""

import errno
from functools import wraps

from aiohttp import web

from ..storage.reservations import ReservationConflict


def endpoint(handler):
    @wraps(handler)
    async def respond(request):
        try:
            result = await handler(request)
            if isinstance(result, web.StreamResponse):
                return result
            return web.json_response(result, headers={"Cache-Control": "no-store"})
        except ReservationConflict as exc:
            status, message = 409, str(exc)
        except FileExistsError:
            status, message = (
                409,
                "This folder has an item with the same name. Please change the name.",
            )
        except (FileNotFoundError, NotADirectoryError, KeyError):
            status, message = (
                404,
                "Could not find this item, please refresh it and try again.",
            )
        except PermissionError:
            status, message = (
                403,
                "This location cannot be written or accessed. Please select another folder.",
            )
        except ValueError as exc:
            status, message = 400, str(exc)
        except OSError as exc:
            status, message = (
                409,
                {
                    errno.ENOTEMPTY: "Remove the contents of the folder first and then delete the folder.",
                    errno.EXDEV: "These two positions are located on different disks and cannot be moved directly.",
                    errno.ENOSPC: "Not enough disk space.",
                    errno.EROFS: "This location is read-only.",
                }.get(
                    exc.errno,
                    "The operation is not complete, please check folder privileges and available space.",
                ),
            )
        return web.json_response({"error": message}, status=status)

    return respond


async def json_body(request):
    if request.content_type != "application/json":
        raise ValueError("Use a valid request format.")
    try:
        data = await request.json()
    except (ValueError, UnicodeError) as exc:
        raise ValueError("Could not read the request.") from exc
    if not isinstance(data, dict):
        raise ValueError("Could not read the request.")  # noqa: TRY004 -- invalid request payload
    return data


def field(data, key, default=None):
    value = data.get(key, default)
    if not isinstance(value, str) or "\x00" in value:
        raise ValueError("No valid name or location is available.")
    return value
