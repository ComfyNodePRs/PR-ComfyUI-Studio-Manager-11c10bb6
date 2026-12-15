"""Qwen3-TTS inference using the official local model API."""


def synthesize(
    directory,
    *,
    operation,
    text,
    device,
    speaker,
    description,
    reference,
    reference_text,
):
    import torch
    from qwen_tts import Qwen3TTSModel

    dtype = torch.float32
    if device.startswith("cuda"):
        dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    model = Qwen3TTSModel.from_pretrained(
        str(directory), device_map=device, dtype=dtype, local_files_only=True
    )
    if operation == "clone":
        clips, rate = model.generate_voice_clone(
            text=text,
            language="Auto",
            ref_audio=str(reference),
            ref_text=reference_text or None,
            x_vector_only_mode=not reference_text,
        )
    elif operation == "design":
        clips, rate = model.generate_voice_design(
            text=text, language="Auto", instruct=description
        )
    else:
        clips, rate = model.generate_custom_voice(
            text=text, language="Auto", speaker=speaker, instruct=description or None
        )
    return clips[0], rate
