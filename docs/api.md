# Studio Manager HTTP API

[English README](../README.md) · [简体中文](../README.zh.md)

Use the ComfyUI server's base URL and the prefix `/studio-manager`. Send JSON for writes unless uploading a file. Paths refer to the machine running ComfyUI. Access to these routes includes file changes and the use of saved download credentials. Restrict access to trusted clients.

## Inspect the instance

`GET /studio-manager/instance` returns the absolute ComfyUI program `directory` and a `scene`. A separate `--base-directory` changes the data location only. The first matching directory determines the scene.

| Directory | Scene |
| --- | --- |
| `/.autodl/MiniMax` | `autodl-app` |
| `/root/autodl-tmp` | `autodl-container` |
| Neither | `standard` |

If ComfyUI-Manager is already running and exposes its configuration, `manager` includes `network_mode` and `security_level`.

## Find a destination

| Request | Result |
| --- | --- |
| `GET /studio-manager/roots` | `roots` with the ID, label, path, kind and write access of each model library. |
| `GET /studio-manager/files?root=models&path=checkpoints` | `entries` and `writable` for a folder. Use an empty `path` for the library root. |
| `GET /studio-manager/categories` | Registered folders for each model category in search order. |
| `GET /studio-manager/catalog/{group}` | Entries across the category's folders. Pass `folder` for one level, `q` to search or `folders_only=true` for directories. |
| `GET /studio-manager/voice-models` | `directories` mapping complete speech packages to their absolute paths. |
| `GET /studio-manager/voice-package?directory=VoxCPM2` | `ready`, `location` and a writable `storage` destination when available. The package keys are in [packages.json](../speech/packages.json). |

Studio Manager uses the first complete speech model in the registered `TTS` folders. If none is complete, it selects the first existing copy for repair. New packages use the first registered folder. When `storage` is `null`, the selected location is unavailable for writes.

### Speech nodes in API workflows

Use the following `class_type` values in ComfyUI prompts. The [node definitions](../speech/nodes.py) list each node's inputs. All nine nodes return one `AUDIO` output.

| Engine | Read Aloud | Clone Voice | Design Voice |
| --- | --- | --- | --- |
| Qwen3-TTS | `StudioQwenTTS` | `StudioQwenClone` | `StudioQwenDesign` |
| VoxCPM2 | `StudioVoxTTS` | `StudioVoxClone` | `StudioVoxDesign` |
| Breeze TTS 2 | `StudioBreezeTTS` | `StudioBreezeClone` | `StudioBreezeDesign` |

### Batch links

Post a JSON object with a `commands` string to `/studio-manager/symlinks/preview`. Use one `ln -s` line per file, up to 256 lines. Review `rows`, then send the same body to `/studio-manager/symlinks/execute`. An invalid row prevents the batch from starting. Check each row again after execution for any failures.

## Transfers

Use a writable library ID as `root` and a relative folder as `path`. This example downloads a single file into the existing `checkpoints` folder. Replace the example URL with a direct link to your model file.

```sh
curl -X POST http://127.0.0.1:8188/studio-manager/transfers \
  -H 'Content-Type: application/json' \
  -d '{
    "kind": "download",
    "root": "models",
    "path": "checkpoints",
    "url": "https://models.example/checkpoints/model.safetensors",
    "name": "model.safetensors"
  }'
```

| Request | Result |
| --- | --- |
| `POST /studio-manager/transfers` | Submit a download, installation or upload. The response contains a `task`. |
| `GET /studio-manager/transfers` | All `tasks`, newest first. |
| `GET /studio-manager/transfers/{id}` | One `task` with `kind`, `phase`, `status`, `received`, `total`, `error` and available `actions`. |
| `POST /studio-manager/transfers/{id}/{action}` | Use an action listed on the task. `stop` and `retry` return `task`. `discard` returns `ok` and `storage_cleaned`. |

A queued transfer reserves its destination. Conflicts return HTTP 409. The queue processes up to two tasks at once. Check `task.status` for completion or failure after submission. The server accepts a stop while queued, uploading or downloading. Once saving, extraction or installation starts, wait for completion.

### Download or install

- `kind: "download"` takes `url` and optional `name` and `sha256`. A single-file download preserves an existing file of the same name.
- `kind: "install"` takes a destination folder and one source from the table below. An installation stages and validates files before merging them. **It can replace existing files in that folder.** A conflicting change during the transfer stops the merge and rolls back any replacements already made.

| Source | Value |
| --- | --- |
| `url` | A ZIP or TAR download URL. |
| `public_path` | Absolute path of an archive in the public model library. The server requires this path to be under `/.autodl`. |
| `files` | An object mapping relative file paths to full download URLs. Nested paths are supported. |

For an archive, `subdirectory` selects the folder whose contents should go directly into the destination. `preferred_subdirectories` lists candidates when an archive contains several versions. Optional `core` lists groups of required files. At least one valid file per group must exist, for example `[["model.safetensors"], ["audiovae.safetensors", "audiovae.pth"]]`.

Use `sha256` for an archive or a single file. For a resumable bundle, send `hashes` with exactly the same keys as `files` and a lowercase SHA-256 digest for each. Optional `size_bytes` specifies the total size of a verified bundle for progress reporting. Set `anonymous` to `true` to download full URLs over HTTP(S) without provider clients or saved tokens.

After a restart, single-file downloads and verified bundles can return as `stopped`. Use `retry` to resume. Verified files are checked again and reused. Partial HTTP downloads need byte-range support and a stable file identifier or modification time. Resubmit other installations from the beginning. Discarding a completed record keeps its files.

### Upload

Send the raw file body with `Content-Type: application/octet-stream` to `POST /studio-manager/transfers`. Put the following parameters in the query string.

| Kind | Parameters |
| --- | --- |
| `upload` | `kind=upload`, `root`, `path`, `name` |
| `install` | `kind=install`, `root`, `path` and optional JSON arrays `core` and `preferred_subdirectories` for a ZIP or TAR |

Both accept an optional random `id` of 32 lowercase hexadecimal characters so a client can track or cancel an upload before the response arrives. The response includes `ok` and `task`. File uploads respond after saving. Archive uploads respond after receipt, so poll the task for the result of extraction and installation. An interrupted upload must be sent again.

## Input and output files

Use `input` or `output` for `{area}`. First call `GET /studio-manager/media/{area}/root` and pass its `root` value to subsequent requests for that area. Media roots are separate from model library IDs.

| Request | Parameters |
| --- | --- |
| `GET /studio-manager/media/{area}/list` | `root` and optional `folder`, `q` or `folders_only=true`. |
| `GET /studio-manager/media/{area}/file` | `root` and relative file `path`. Supports range requests. |
| `POST /studio-manager/media/input/upload` | Raw bytes as above, with `root`, folder `path` and `name` in the query. |
| `POST /studio-manager/media/{area}/rename` | JSON with `root`, file `path` and a new `name` with the same extension. |
| `POST /studio-manager/media/{area}/delete` | JSON with `root` and file `path`. Deletion is permanent. |

Hidden entries and symbolic links are excluded. Only the input area accepts uploads.

## Access tokens and local state

`GET /studio-manager/settings` returns booleans for `huggingface` and `modelscope`. To change a token, post a JSON object with that key to the same route. An empty string clears it. Omitted keys keep their previous values.

ComfyUI's `__studio_manager` system user directory holds `tokens.json` and the `downloads/` journal. These files can contain tokens and signed URLs. Keep them private. See the [route handlers](../routes/) for the full implementation.
