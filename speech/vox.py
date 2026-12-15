"""VoxCPM2 inference without the optional denoiser, ASR or warm-up generation."""


def synthesize(directory, *, text, device, description, reference, reference_text):
    from voxcpm import VoxCPM

    model = VoxCPM(
        voxcpm_model_path=str(directory),
        device=device,
        enable_denoiser=False,
        optimize=False,
    )
    options = {}
    if reference:
        options["reference_wav_path"] = str(reference)
        if reference_text:
            options.update(prompt_wav_path=str(reference), prompt_text=reference_text)
    if description:
        text = f"({description}){text}"
    return model.generate(text=text, **options), model.tts_model.sample_rate
