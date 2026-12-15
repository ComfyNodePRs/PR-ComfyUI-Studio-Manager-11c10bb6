"""Breeze TTS 2 inference with the checkpoint's bundled audio tokenizer."""


def synthesize(
    directory, *, text, device, seed, description, reference, reference_text
):
    from breeze_infer.runtime import (
        load_runtime,
        set_all_seeds,
        update_generation_config_for_breeze,
    )
    from breeze_infer.templates import (
        get_template,
        prepare_inputs,
        select_template_name,
    )

    request = {"text": text}
    if description:
        request["instruction"] = description
    if reference:
        request.update(ref_audio_path=str(reference), ref_text=reference_text)
    template = get_template(select_template_name(request))

    tokenizer, model, codec = load_runtime(
        directory, device=device, attn_implementation="eager"
    )
    update_generation_config_for_breeze(model)
    set_all_seeds(seed)
    inputs = prepare_inputs(
        tokenizer,
        codec,
        model,
        [request],
        template,
        guidance_scale=4.0 if description else 1.0,
        guidance_scale_ref=None,
        guidance_scale_ins=None,
    )
    clips = model.generate(
        **inputs,
        output_audio=True,
        audio_tokenizer=codec,
        max_new_tokens=1500,
        repetition_penalty=1.1,
    )
    return clips[0], codec.get_output_sample_rate()
