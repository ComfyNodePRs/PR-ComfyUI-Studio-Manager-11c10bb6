# ComfyUI-Studio-Manager

English · [简体中文](README.zh.md) · [HTTP API](docs/api.md)

Browse, download and organize models from the ComfyUI sidebar. Link weights from a shared drive so several installations can use the same files. On the canvas, **Studio** adds nine local speech nodes and five MiniMax H3 video editing nodes.

## Installation

Use a working ComfyUI installation with PyTorch, Python 3.11 or newer, pip and venv. Activate its Python environment and run these commands from the ComfyUI directory. If you use `--base-directory`, start in that data directory.

```bash
cd custom_nodes
git clone https://github.com/kuangye-team/ComfyUI-Studio-Manager.git
cd ComfyUI-Studio-Manager
python -m pip install -r requirements.txt
python install.py
```

If ComfyUI comes with a bundled Python, replace `python` with the path to that interpreter.

The last command sets up all three speech engines in a separate `studio-speech` environment under ComfyUI's Python prefix. It reuses PyTorch and installs its own version of Transformers. You can skip this step if you only need the model manager. Model weights are downloaded separately.

Restart ComfyUI, refresh the browser and open **Model management** in the sidebar. The bundled interface uses English or Chinese according to your browser preferences.

## Model management

![Expanded Studio Manager showing example checkpoints, a shared model link and the file menu](docs/images/library.en.png)

1. Open a folder such as `checkpoints` or `loras` and search by name. Use **Change location** to switch between registered libraries. The **⋯** menu lets you rename, move or delete an item.
2. Choose **Upload** for a local file or **Download** for a file URL. Check the destination and optionally rename the download. Existing files with the same name are preserved.
3. Open **Transfers** to follow progress. Two tasks can run at once. Downloads continue with the sidebar closed. Keep the browser tab open until local uploads finish.

The **Download** dialog accepts individual Hugging Face `blob` and `resolve` links, `hf-mirror.com` links, ModelScope file links and direct HTTP(S) URLs. For private models, add a Hugging Face or ModelScope token under **Access tokens**. Requests to `hf-mirror.com` are anonymous.

After a stop or restart, choose **Resume download**. A direct download restarts from the beginning if the server cannot resume it or the remote file changed. Removing a completed record keeps the file. Deleting an unfinished download removes its partial data.

> [!IMPORTANT]
> Only give trusted users access to this ComfyUI instance. Its users share the model library and can download with the saved tokens. The plugin also exposes file operations for the instance's input and output folders. Deleting a regular file is permanent.

### Share models with symbolic links

Open a file's **⋯** menu and choose **Create link**. Pick a writable destination and a name. Deleting the link leaves the original file in place.

To add a read-only source, set `STUDIO_MANAGER_SOURCE_DIRS` before starting ComfyUI. Use existing absolute paths, separated by `:` on Linux and macOS or `;` on Windows.

For several files, open **Symbolic links** and paste one line per file. This example uses `/mnt/Shared Models` as a configured shared source. Use absolute paths on the ComfyUI host, quote paths containing spaces and create the destination folder first.

```sh
ln -s "/mnt/Shared Models/model.safetensors" /opt/ComfyUI/models/checkpoints/model.safetensors
```

Select **Check commands**, review the paths, then select **Create links**. Matching links are skipped and conflicts are flagged. Windows needs permission to create symbolic links.

## Speech

Under **Studio → Speech**, each engine has **Read Aloud**, **Clone Voice** and **Design Voice** nodes. Each returns one `AUDIO` output. Download the complete model directory for the operation you want.

| Model | Folder under `models/TTS/` | Files and variants |
| --- | --- | --- |
| [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) | `qwen3_tts/Qwen3-TTS-12Hz-<size>-<variant>/` | Use `CustomVoice` for preset speakers or `Base` for cloning (0.6B or 1.7B). `VoiceDesign` requires 1.7B. Keep `speech_tokenizer/`. |
| [VoxCPM2](https://huggingface.co/openbmb/VoxCPM2) | `VoxCPM2/` | All three nodes share one model. Include `audiovae.safetensors` or `audiovae.pth`. |
| [Breeze TTS 2](https://huggingface.co/BreezeBlue/Breeze-TTS-2) | `Breeze-TTS-2/` | Keep both weight shards, their index and `audio_tokenizer/` together. |

### Generate your first clip

From the directory that contains `models/`, use the Hugging Face CLI to download [Qwen3-TTS 0.6B CustomVoice](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice) (about 2.5 GB).

```bash
hf download Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice --local-dir models/TTS/qwen3_tts/Qwen3-TTS-12Hz-0.6B-CustomVoice
```

Add **Qwen3-TTS · Read Aloud**, select the 0.6B model, choose a speaker and enter a sentence. Connect `AUDIO` to **Preview Audio** or **Save Audio (Advanced)** and run the workflow.

- **Clone Voice** takes a recording from **Load Audio**. Use a voice with the speaker's permission. Breeze also requires an exact transcript in `reference_text`.
- **Design Voice** takes a `voice_description` such as “Warm, quiet voice with a slow, even pace.”

If a node reports missing files, compare the folder with [the model file list](speech/packages.json). Studio Manager searches registered `TTS` folders in order and uses the first complete copy. Restart ComfyUI after changing the registered folders.

## MiniMax H3 video editing

The five nodes under **Studio → Video** work with ComfyUI's native `comfy_extras.nodes_minimax_h3` module. Supply the H3 weights, sampler and decoders in your workflow.

| Node | Purpose |
| --- | --- |
| `StudioH3Clip` | Prepare up to 14 seconds of video and keep the original timing and audio in `cut`. |
| `StudioH3Remake` | Use an edited still and its `frame_time` in seconds to change a scene (`edit`) or replace the subject (`swap`). |
| `StudioH3Transition` | Prepare a continuation (`extend`), a transition between clips (`bridge`) or a replacement segment (`retake`). |
| `StudioH3Guides` | Guide generation with the frames and audio on either side of a transition. |
| `StudioH3Finish` | Trim padding, rejoin the surrounding footage and return frames, audio and frame rate. |

For a reference edit, connect `StudioH3Clip`'s `frames` and `cut` to `StudioH3Remake`'s `source` and `cut`. Add the edited image and prompt. After sampling and decoding, send the decoded frames and the same `cut` to `StudioH3Finish` to restore the original soundtrack.

## Development

See the [HTTP API](docs/api.md) for model packages, media files and transfer controls. Run the tests from the plugin directory. They use temporary files, local HTTP servers and model doubles. The commands below were tested with ComfyUI 0.47.0's Python 3.13 environment and Node.js 24.

```bash
python -m unittest discover -s tests
node --test tests/transfers.test.mjs
```

### Releases

[CI](.github/workflows/ci.yml) runs on pushes to `feature-*`, `release-*` and `main`, on tag pushes and on pull requests. You can also run it manually. These checks never publish a package.

To ship a version, update `project.version` in [pyproject.toml](pyproject.toml) and publish a stable GitHub Release with a matching tag, such as `v1.0.0`. The [release workflow](.github/workflows/publish.yml) runs CI on the tagged commit. After the checks pass, it attaches `dist.tar.gz` to the release, uploads it as an Actions artifact and publishes to Comfy Registry using the `REGISTRY_ACCESS_TOKEN` repository secret. Pre-releases run CI only.

## License

Studio Manager is licensed under [GPL-3.0-only](LICENSE.txt). The [bundled Breeze inference code](speech/breeze_infer/README.md) uses [Apache-2.0](speech/breeze_infer/LICENSE.txt). The Lucide icons carry an [ISC notice](web/icons.svg).

Model licenses apply separately. The [Breeze TTS 2 license](https://huggingface.co/BreezeBlue/Breeze-TTS-2/blob/main/LICENSE) limits use of the model and its outputs to research and non-commercial purposes unless you obtain a separate commercial license.
