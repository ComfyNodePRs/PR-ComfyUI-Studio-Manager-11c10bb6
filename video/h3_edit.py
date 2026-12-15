"""Apply an edited still to a video while keeping its original soundtrack."""

import torch.nn.functional as F

from .h3_video import FPS, RATE, aligned, soundtrack


def _timestamp(frames):
    minutes, ms = divmod(round(frames * 1000 / FPS), 60000)
    return f"{minutes:02d}:{ms // 1000:02d}.{ms % 1000:03d}"


def _describe(mode, prompt, frame, cut):
    if mode == "swap":
        subject = "the new lead performer shown in <Picture 1>"
        action = "The lead changes identity and follows the original performance."
        continuity = "Gestures, expressions and the other performers follow <Video 1>."
    else:
        subject = "the area edited in <Picture 1>"
        action = "The edit follows the scene through movement and changes of viewpoint."
        continuity = (
            "Only the marked appearance changes. Surrounding details follow <Video 1>."
        )
    sound = (
        "Original location sound stays in sync."
        if cut.original_audio is not None
        else "Silence."
    )
    description = (
        f"[Shot 1] 00:00.000 - {_timestamp(cut.length - 1)}. "
        f"At {_timestamp(frame)}, <Subject 1> matches <Picture 1>. "
        "Its appearance stays consistent through occlusions on either side of this moment."
    )
    return "\n".join(
        (
            f"subject_definitions: <Subject 1> is {subject}. <Video 1> supplies the camera path and timing.",
            f"summary: {prompt.strip() or action}",
            f"retention_analysis: {action} {continuity}",
            f"detailed_description: {description}",
            f"overall_soundscape: {sound}",
            "non_diegetic_music: The score is unchanged.",
        )
    )


def _preserve_audio(latent, audio_vae, original_audio):
    from comfy.nested_tensor import NestedTensor
    from comfy_extras.nodes_minimax_h3 import AUDIO_LATENT_FPS

    video, audio = latent["samples"].unbind()
    if original_audio is not None:
        # Feed complete windows so Comfy's VAE input crop cannot discard the last one.
        wave = soundtrack(original_audio, audio.shape[-1] * RATE // AUDIO_LATENT_FPS)
        audio.copy_(audio_vae.encode(wave.movedim(1, -1)))
    latent["noise_mask"] = NestedTensor(
        (
            video.new_ones((1, 1, *video.shape[2:])),
            audio.new_zeros((1, 1, *audio.shape[2:])),
        )
    )


class H3Edit:
    CATEGORY = "Studio/Video"
    FUNCTION = "prepare"
    RETURN_TYPES = ("MODEL", "CONDITIONING", "LATENT")
    RETURN_NAMES = ("model", "positive", "latent")

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model": ("MODEL",),
                "clip": ("CLIP",),
                "vae": ("VAE",),
                "audio_vae": ("VAE",),
                "source": ("IMAGE",),
                "reference": ("IMAGE",),
                "cut": ("STUDIO_VIDEO_CUT",),
                "mode": (["edit", "swap"],),
                "prompt": ("STRING", {"multiline": True}),
                "frame_time": ("FLOAT", {"min": 0, "default": 0}),
            }
        }

    def prepare(
        self,
        model,
        clip,
        vae,
        audio_vae,
        source,
        reference,
        cut,
        mode,
        prompt,
        frame_time,
    ):
        import node_helpers
        from comfy_extras.nodes_minimax_h3 import (
            EmptyMiniMaxH3LatentAV,
            MiniMaxH3AddGuide,
        )

        length, height, width = source.shape[:3]
        if (
            length != aligned(length)
            or not 0 < cut.length <= length
            or min(height, width) < 32
            or height % 32
            or width % 32
        ):
            raise ValueError("Use the frames and timing from the same prepared video.")
        if not len(reference):
            raise ValueError("Choose an edited frame.")
        frame = round(frame_time * FPS) if 0 <= frame_time < cut.length / FPS else -1
        if not 0 <= frame < cut.length:
            raise ValueError(
                "Choose a frame within the part of the video you are editing."
            )
        text = _describe(mode, prompt, frame, cut)
        positive = clip.encode_from_tokens_scheduled(clip.tokenize(text))
        (latent,) = EmptyMiniMaxH3LatentAV.execute(width, height, length).result

        # Match the full-frame resize used by H3Clip, including the edges of the shot.
        still = reference[:1, ..., :3]
        if still.shape[1:3] != (height, width):
            still = F.interpolate(
                still.movedim(-1, 1), (height, width), mode="bilinear", antialias=True
            ).movedim(1, -1)
        (guided,) = MiniMaxH3AddGuide.execute(
            positive, latent, frame, vae=vae, image=still
        ).result
        anchors = guided[0][1]["minimax_keyframes"]
        picture = anchors[0]["latent"]
        motion = vae.encode(source[..., :3])
        refs = [
            {
                "kind": "video",
                "latent": motion,
                "latent_t": motion.shape[2],
                "latent_h": motion.shape[3],
                "latent_w": motion.shape[4],
                "ref_audio_t": 0,
            },
            {
                "kind": "image",
                "latent": picture,
                "latent_h": picture.shape[3],
                "latent_w": picture.shape[4],
            },
        ]
        positive = node_helpers.conditioning_set_values(
            positive, {"minimax_refs": refs}
        )
        # At H3's shift of 12, 4/7 maps to sigma 0.9, releasing the last two of six steps.
        positive = node_helpers.conditioning_set_values_with_timestep_range(
            positive,
            {"minimax_keyframes": anchors},
            end_percent=4 / 7,
        )
        _preserve_audio(latent, audio_vae, cut.original_audio)
        return model, positive, latent
