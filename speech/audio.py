"""Convert ComfyUI audio to mono recordings and read back generated speech."""


def write_reference(path, audio, engine):
    import soundfile as sf
    import torch

    samples = audio["waveform"]
    rate = int(audio["sample_rate"])
    if samples.ndim != 3 or samples.shape[0] != 1 or not samples.numel() or rate <= 0:
        raise ValueError("Choose one recording with audible speech.")
    if engine == "vox" and samples.shape[-1] > rate * 50:
        raise ValueError("Choose a recording of up to 50 seconds.")
    mono = samples[0].detach().to(device="cpu", dtype=torch.float32).mean(0)
    if not torch.isfinite(mono).all() or not mono.any():
        raise ValueError("Choose a recording with audible speech.")
    sf.write(path, mono.numpy(), rate, subtype="PCM_16")


def read_output(path):
    import soundfile as sf
    import torch

    data, rate = sf.read(path, dtype="float32", always_2d=True)
    samples = torch.from_numpy(data.T).unsqueeze(0)
    if not samples.numel() or not torch.isfinite(samples).all() or not samples.any():
        raise RuntimeError(
            "No speech was generated. Check the text and voice recording."
        )
    return {"waveform": samples.contiguous(), "sample_rate": rate}
