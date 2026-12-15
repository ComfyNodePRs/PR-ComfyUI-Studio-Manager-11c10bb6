"""Local Python backend entry point. The working directory belongs to this job."""

import json
import random
from pathlib import Path


def generate(request):
    import numpy as np
    import soundfile as sf
    import torch

    seed = request["seed"]
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    directory = Path(request["directory"])
    reference = Path("reference.wav")
    common = {
        "text": request["text"],
        "description": request["description"],
        "device": request["device"],
        "reference": reference if reference.is_file() else None,
        "reference_text": request["reference_text"],
    }
    engine = request["engine"]
    if engine == "vox":
        import vox

        samples, rate = vox.synthesize(directory, **common)
    elif engine == "qwen":
        import qwen

        samples, rate = qwen.synthesize(
            directory,
            operation=request["operation"],
            speaker=request["speaker"],
            **common,
        )
    elif engine == "breeze":
        import breeze

        samples, rate = breeze.synthesize(directory, seed=seed, **common)
    else:
        raise ValueError("Choose a supported voice model.")
    if isinstance(samples, torch.Tensor):
        samples = samples.detach().float().cpu().numpy()
    sf.write("speech.wav", samples, rate, subtype="FLOAT")


if __name__ == "__main__":
    request = json.loads(Path("request.json").read_text(encoding="utf-8"))
    try:
        generate(request)
    except ImportError:
        Path("error.txt").write_text(
            "Reinstall Studio Manager to restore speech support.",
            encoding="utf-8",
        )
        raise
