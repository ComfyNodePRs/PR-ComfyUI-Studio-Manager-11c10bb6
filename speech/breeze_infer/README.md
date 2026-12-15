# Breeze TTS 2 inference

Studio Manager bundles the eager inference modules from [BreezeBlue's PyTorch release](https://github.com/breezeblue-ai/breeze-tts/tree/a43d19e718b322e1cb3b2aa66f6d37d7945f4b21) under the [Apache License 2.0](LICENSE.txt). Upstream distributes these modules as source. Bundling them keeps installation independent of Git and avoids fetching executable code alongside model weights.

The package contains `breeze_infer/{__init__,audio,runtime,templates}.py` and the required modules from `models/`. The streaming server, CUDA graph runner, sample media and weights are excluded.

Studio Manager nests `models` under `breeze_infer` and uses a relative import in `runtime.py`. In `models/breeze.py`, one comment is translated to English. In `models/generation_breeze.py`, an empty result raises an error to avoid writing to a global log or decoding placeholder audio.

The [model license](https://huggingface.co/BreezeBlue/Breeze-TTS-2/blob/3e28c5151381a722f1d8661b4118c298caa77aa4/LICENSE) applies separately to the weights and generated speech.
