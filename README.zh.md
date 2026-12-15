# ComfyUI-Studio-Manager

[English](README.md) · 简体中文 · [HTTP API](docs/api.md)

在 ComfyUI 侧栏里浏览、下载和整理模型。多套 ComfyUI 可以通过软链接共用一份权重，节省磁盘空间。画布中的 **Studio** 分类还提供 9 个本地语音合成节点和 5 个 MiniMax H3 视频编辑节点。

## 安装

先确认 ComfyUI 和 PyTorch 能正常运行。完整安装需要 Python 3.11 或更高版本，以及 pip 和 venv。激活 ComfyUI 的 Python 环境，在 ComfyUI 根目录执行以下命令。如果启动时指定了 `--base-directory`，请从对应的数据目录开始执行。

```bash
cd custom_nodes
git clone https://github.com/kuangye-team/ComfyUI-Studio-Manager.git
cd ComfyUI-Studio-Manager
python -m pip install -r requirements.txt
python install.py
```

使用整合包时，请将命令中的 `python` 换成整合包自带的 Python 解释器路径。

最后一条命令会在 ComfyUI 的 Python 环境目录下创建 `studio-speech`，为三个语音引擎单独安装 Transformers 等依赖，并复用现有的 PyTorch。只使用模型管理功能时可以跳过这一步。安装和启动都不会自动下载模型权重。

重启 ComfyUI，刷新浏览器，在侧栏打开 **模型管理**。插件自带前端，会根据浏览器的语言偏好显示中文或英文。

## 模型管理

![展开的模型管理面板，展示示例模型、共享文件关联和文件操作菜单](docs/images/library.zh.png)

1. 打开 `checkpoints`、`loras` 等文件夹，在当前目录按名称搜索。通过 **切换文件位置** 切换已注册的模型库。文件右侧的 **⋯** 菜单提供重命名、移动和删除操作。
2. 从本机添加文件时选择 **上传**，从网络获取文件时选择 **下载**。确认保存位置，按需修改下载文件名。已有的同名文件会保留。
3. 在 **传输任务** 中查看进度。最多同时处理两个任务。关闭侧栏后，下载仍会继续。本地文件上传完成前，请保持浏览器标签页打开。

**下载** 支持 Hugging Face 的 `blob` 和 `resolve` 文件链接、`hf-mirror.com` 文件链接、魔搭 ModelScope 文件链接，以及 HTTP(S) 直链。下载私有模型前，在 **访问密钥** 中填写对应平台的令牌。访问 `hf-mirror.com` 时使用匿名请求。

停止任务或重启 ComfyUI 后，可选择 **继续下载**。如果直链服务器不支持断点续传，或远端文件已变更，任务会从头下载。移除已完成的记录会保留文件，删除未完成的下载任务则会清理已下载的部分。

> [!IMPORTANT]
> 请只向可信用户开放 ComfyUI 实例。使用同一实例的人共享模型库，也能使用已保存的密钥下载模型。插件还提供操作输入和输出目录文件的接口。删除普通文件后无法恢复。

### 用软链接共享模型

打开文件右侧的 **⋯** 菜单，选择 **创建关联**，指定可写的目标文件夹和文件名。删除软链接会保留源文件。

如需添加只读的共享来源，请在启动 ComfyUI 前设置环境变量 `STUDIO_MANAGER_SOURCE_DIRS`，填写已有目录的绝对路径。多个路径在 Linux 和 macOS 下用 `:` 分隔，在 Windows 下用 `;` 分隔。

批量创建时，打开 **软链接**，每行粘贴一条命令。下例假设已将 `/mnt/Shared Models` 添加为共享来源。请换成运行 ComfyUI 的机器上的绝对路径，给含空格的路径加引号，并提前创建目标文件夹。

```sh
ln -s "/mnt/Shared Models/model.safetensors" /opt/ComfyUI/models/checkpoints/model.safetensors
```

点击 **解析命令**，逐行核对路径后再点击 **提交执行**。插件会跳过已有的相同链接，并标出命名冲突。Windows 需要具备创建软链接的权限。

## 语音合成

在 **Studio → Speech** 中，每个引擎都提供朗读（**Read Aloud**）、声音克隆（**Clone Voice**）和声音设计（**Design Voice**）三个节点，均输出一路 `AUDIO`。请按所需功能下载完整的模型目录。

| 模型 | 相对于 `models/TTS/` 的目录 | 版本和文件要求 |
| --- | --- | --- |
| [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) | `qwen3_tts/Qwen3-TTS-12Hz-<size>-<variant>/` | 预设音色用 `CustomVoice`，克隆用 `Base`，两者都有 0.6B 和 1.7B 版本。`VoiceDesign` 仅支持 1.7B。请保留 `speech_tokenizer/`。 |
| [VoxCPM2](https://huggingface.co/openbmb/VoxCPM2) | `VoxCPM2/` | 三个节点共用一套模型。目录中需包含 `audiovae.safetensors` 或 `audiovae.pth`。 |
| [Breeze TTS 2](https://huggingface.co/BreezeBlue/Breeze-TTS-2) | `Breeze-TTS-2/` | 请保留两个权重分片、索引文件和 `audio_tokenizer/` 子目录。 |

### 合成第一段语音

进入包含 `models/` 的目录，用 Hugging Face 命令行工具下载 [Qwen3-TTS 0.6B CustomVoice](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice)（约 2.5 GB）。

```bash
hf download Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice --local-dir models/TTS/qwen3_tts/Qwen3-TTS-12Hz-0.6B-CustomVoice
```

在画布中添加 **Qwen3-TTS · Read Aloud**，选择 0.6B 模型和一个预设音色，输入一句话。将 `AUDIO` 输出连接到 **Preview Audio** 或 **Save Audio (Advanced)**，运行工作流即可试听或保存。

- 使用 **Clone Voice** 时，将 **Load Audio** 载入的参考录音接到节点上。请先征得说话人同意。Breeze 还要求在 `reference_text` 中填写准确的逐字稿。
- 使用 **Design Voice** 时，在 `voice_description` 中描述想要的声音，例如“声音温和轻柔，语速稍慢，节奏平稳”。

如果节点提示缺少文件，请对照[模型文件清单](speech/packages.json)检查目录。插件会按 ComfyUI 注册 `TTS` 目录的顺序，选用第一份完整的模型。修改注册目录后请重启 ComfyUI。

## MiniMax H3 视频编辑

**Studio → Video** 下的五个节点配合 ComfyUI 内置的 `comfy_extras.nodes_minimax_h3` 模块使用。请另行准备 H3 权重，并在工作流中配置采样和解码节点。

| 节点 | 用途 |
| --- | --- |
| `StudioH3Clip` | 预处理最长 14 秒的视频，将原始时间信息和音轨保存在 `cut` 中。 |
| `StudioH3Remake` | 根据编辑过的参考帧和对应时间 `frame_time`（秒）修改场景（`edit`）或替换主体（`swap`）。 |
| `StudioH3Transition` | 准备视频续写（`extend`）、两段视频之间的过渡（`bridge`）或局部重拍（`retake`）。 |
| `StudioH3Guides` | 使用过渡片段前后的画面和音频引导生成。 |
| `StudioH3Finish` | 去掉填充帧，拼接保留的片段，输出画面、音频和帧率。 |

做参考帧编辑时，将 `StudioH3Clip` 的 `frames` 和 `cut` 分别接到 `StudioH3Remake` 的 `source` 和 `cut`，再提供参考图和提示词。采样并解码后，将生成的画面和同一份 `cut` 接到 `StudioH3Finish`，即可恢复原片音轨。

## 开发与测试

模型包安装、输入输出文件管理和传输控制详见 [HTTP API 文档](docs/api.md)。请在插件目录下运行测试。测试使用临时文件、本地 HTTP 服务和模拟模型，无需下载权重。以下命令已在 ComfyUI 0.47.0 的 Python 3.13 环境和 Node.js 24 下验证。

```bash
python -m unittest discover -s tests
node --test tests/transfers.test.mjs
```

### 版本发布

推送到 `feature-*`、`release-*` 或 `main` 分支、推送标签、提交 PR 或手动运行 [CI](.github/workflows/ci.yml) 时，只做检查，不上传插件或产物。

发布时，先更新 [pyproject.toml](pyproject.toml) 中的 `project.version`，再用对应标签（如 `v1.0.0`）在 GitHub 发布正式版 Release。[发布工作流](.github/workflows/publish.yml) 会对标签指向的提交运行 CI。检查通过后，将 `dist.tar.gz` 上传到该 Release 和 Actions 产物区，并使用仓库密钥 `REGISTRY_ACCESS_TOKEN` 将插件发布到 Comfy Registry。预发布版只运行 CI。

## 许可证

Studio Manager 使用 [GPL-3.0-only](LICENSE.txt)。[内置的 Breeze 推理代码](speech/breeze_infer/README.md)使用 [Apache-2.0](speech/breeze_infer/LICENSE.txt)。Lucide 图标的 [ISC 许可声明](web/icons.svg)随源文件提供。

各模型另有许可条款。根据 [Breeze TTS 2 模型许可](https://huggingface.co/BreezeBlue/Breeze-TTS-2/blob/main/LICENSE)，模型及其输出仅限研究和非商业用途，商业使用须另行取得授权。
