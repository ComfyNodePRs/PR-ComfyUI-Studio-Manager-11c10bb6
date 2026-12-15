"""Prepare a shared 24 fps timeline for H3 and splice only the requested frames."""

from typing import NamedTuple

import torch
import torch.nn.functional as F

FPS = 24
RATE = 32000


class VideoCut(NamedTuple):
    offset: int
    length: int
    before: tuple = ()
    after: tuple = ()
    original_audio: dict | None = None
    size: tuple = ()
    fps: float = FPS


def samples(frames):
    return round(frames * RATE / FPS)


def soundtrack(audio, length):
    if audio is None:
        return torch.zeros(1, 2, length)
    wave = audio["waveform"][:1, :2].float().cpu()
    if audio["sample_rate"] != RATE:
        from comfy.audio import resample

        wave = resample(wave, audio["sample_rate"], RATE)
    return F.pad(wave.expand(1, 2, -1)[..., :length], (0, max(0, length - wave.shape[-1])))


def audio_track(wave):
    return {"waveform": wave, "sample_rate": RATE}


def edit_format(video, edit_size, target_width=0, target_height=0):
    width, height = video.get_dimensions()
    scale = min(480 / min(height, width), 832 / max(height, width))
    if edit_size == "original":
        scale = min(1, scale)
    size = tuple(max(2, 2 * int((side * scale + 1e-6) / 2)) for side in (height, width))
    if edit_size == "custom":
        if (not 2 <= target_height <= size[0] or not 2 <= target_width <= size[1]
                or target_width % 2 or target_height % 2
                or abs(target_width * height - target_height * width) >= 2 * max(width, height)):
            raise ValueError("Keep the original video proportions and stay within the size limit.")
        size = target_height, target_width
    return size, float(video.get_frame_rate())


def read_clip(video, size=None, limit=None, fit=False):
    # Bound peak decode memory on long, high-resolution inputs.
    duration = video.get_duration()
    if limit is not None:
        duration = min(duration, limit)
    count = round(duration * FPS)
    if count < 1:
        raise ValueError("Choose a longer video.")
    frames = None
    wave = None
    for start in range(0, count, FPS):
        stop = min(count, start + FPS)
        part = video.as_trimmed(start / FPS, (stop - start) / FPS, strict_duration=False)
        data = part.get_components()
        images = data.images[..., :3]
        if not len(images):
            raise ValueError("This video could not be read. Try another clip.")
        if size is None:
            h, w = images.shape[1:3]
            scale = min(1, 480 / min(h, w), 832 / max(h, w))
            size = tuple(max(32, round(side * scale / 32) * 32) for side in (h, w))
        if frames is None:
            frames = images.new_empty((count, *size, 3))
        index = (torch.arange(stop - start) * float(data.frame_rate) / FPS).round().long()
        batch = images[index.clamp_max(len(images) - 1)].movedim(-1, 1)
        h, w = batch.shape[-2:]
        if not fit:
            crop_h, crop_w = min(h, round(w * size[0] / size[1])), min(w, round(h * size[1] / size[0]))
            y, x = (h - crop_h) // 2, (w - crop_w) // 2
            batch = batch[:, :, y:y + crop_h, x:x + crop_w]
        frames[start:stop] = F.interpolate(batch, size, mode="bilinear", antialias=True).movedim(1, -1)
        if data.audio is not None:
            if wave is None:
                wave = torch.zeros(1, 2, samples(count))
            a, b = samples(start), samples(stop)
            wave[..., a:b] = soundtrack(data.audio, b - a)
    return frames, wave


def aligned(length):
    return length + (5 - length) % 17


class H3Clip:
    CATEGORY = "Studio/Video"
    FUNCTION = "prepare"
    RETURN_TYPES = ("IMAGE", "AUDIO", "INT", "INT", "INT", "STUDIO_VIDEO_CUT")
    RETURN_NAMES = ("frames", "audio", "width", "height", "length", "cut")

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "video": ("VIDEO",),
            "duration": ("FLOAT", {"default": 5, "min": 0.1, "max": 14}),
        }, "optional": {
            "edit_size": (["original", "maximum", "custom"],),
            "width": ("INT", {"default": 0, "min": 0, "max": 1344}),
            "height": ("INT", {"default": 0, "min": 0, "max": 1344}),
        }}

    def prepare(self, video, duration, edit_size=None, width=0, height=0):
        # Reference generation may crop to a new aspect ratio. Edits keep the full frame.
        size, fps = edit_format(video, edit_size, width, height) if edit_size else ((), FPS)
        grid = tuple(max(64, round(side / 32) * 32) for side in size)
        frames, wave = read_clip(video, grid or ((height, width) if width and height else None),
                                 limit=duration, fit=bool(size))
        n, h, w = frames.shape[:3]
        length = aligned(max(90, n))
        # Pad for sampling only. Do not add frozen frames to the exported video.
        padded = frames if length == n else torch.cat((frames, frames[-1:].expand(length - n, -1, -1, -1)))
        audio = audio_track(wave) if wave is not None else None
        return padded, audio, w, h, length, VideoCut(0, n, original_audio=audio, size=size, fps=fps)


def context(frames, wave, tail):
    # H3 accepts one still or 5 + 17*k frames. Use the real boundary on short clips.
    n = next(k for k in (39, 22, 5, 1) if k <= len(frames))
    region = slice(-n, None) if tail else slice(n)
    sound = None
    if wave is not None:
        sound = audio_track(wave[..., -samples(n):] if tail else wave[..., :samples(n)])
    return frames[region].clone(), sound


class H3Transition:
    CATEGORY = "Studio/Video"
    FUNCTION = "prepare"
    RETURN_TYPES = ("IMAGE", "AUDIO", "IMAGE", "AUDIO", "INT", "INT", "INT", "INT", "STUDIO_VIDEO_CUT")
    RETURN_NAMES = ("before", "before_audio", "after", "after_audio", "width", "height",
                    "length", "resume_frame", "cut")

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "video": ("VIDEO",),
            "mode": (["extend", "bridge", "retake"],),
            "duration": ("FLOAT", {"default": 3, "min": 0.5, "max": 10}),
        }, "optional": {
            "next_video": ("VIDEO",),
            "edit_size": (["original", "maximum", "custom"],),
            "width": ("INT", {"default": 0, "min": 0, "max": 832}),
            "height": ("INT", {"default": 0, "min": 0, "max": 832}),
            "start": ("FLOAT", {"default": 1, "min": 0}),
        }}

    def prepare(self, video, mode, duration, next_video=None, start=0, edit_size=None, width=0, height=0):
        size, fps = edit_format(video, edit_size, width, height) if edit_size else ((), FPS)
        grid = tuple(max(64, round(side / 32) * 32) for side in size)
        frames, wave = read_clip(video, grid or None, limit=14, fit=bool(size))
        h, w = frames.shape[1:3]
        n = round(duration * FPS)
        left = frames, wave
        right = ()
        if mode == "bridge":
            if next_video is None:
                raise ValueError("Choose a second video.")
            right = read_clip(next_video, (h, w), limit=14)
        elif mode == "retake":
            a = round(start * FPS)
            b = a + n
            if a < 0 or b > len(frames) or (a == 0 and b == len(frames)):
                raise ValueError("Choose a range inside the video and leave some footage before or after it.")
            left = (frames[:a], None if wave is None else wave[..., :samples(a)]) if a else ()
            right = (frames[b:], None if wave is None else wave[..., samples(b):]) if b < len(frames) else ()
        before, sound_a = context(*left, True) if left else (None, None)
        after, sound_b = context(*right, False) if right else (None, None)
        offset = len(before) if left else 0
        resume = offset + n
        length = aligned(max(90, resume + (len(after) if right else 0)))
        return before, sound_a, after, sound_b, w, h, length, resume, VideoCut(offset, n, left, right, size=size, fps=fps)


class H3Finish:
    CATEGORY = "Studio/Video"
    FUNCTION = "export"
    RETURN_TYPES = ("IMAGE", "AUDIO", "FLOAT")

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"images": ("IMAGE",), "cut": ("STUDIO_VIDEO_CUT",)},
                "optional": {"generated_audio": ("AUDIO",)}}

    def export(self, images, cut, generated_audio=None):
        frames, audio = self.assemble(images, cut, generated_audio)
        if cut.fps != FPS:
            count = max(1, round(len(frames) * cut.fps / FPS))
            indices = (torch.arange(count) * FPS / cut.fps).round().long()
            frames = frames[indices.clamp_max(len(frames) - 1)]
        if cut.size and frames.shape[1:3] != cut.size:
            frames = F.interpolate(frames.movedim(-1, 1), cut.size, mode="bilinear",
                                   antialias=True).movedim(1, -1)
        return frames, audio, cut.fps

    def assemble(self, images, cut, generated_audio=None):
        offset, n, left, right, original_audio = cut[:5]
        if len(images) < offset + n:
            raise ValueError("The generated clip is shorter than the requested edit.")
        middle = images[offset:offset + n].cpu()
        if not left and not right:
            return middle, original_audio
        parts = [middle]
        sound = soundtrack(generated_audio, samples(offset) + samples(n))[..., samples(offset):].clone()
        # Fade the generated side of each join without shifting either source.
        fade = torch.linspace(0, 1, min(RATE // 100, sound.shape[-1] // 2))
        waves = [sound]
        if left:
            sound[..., :len(fade)] *= fade
            parts.insert(0, left[0])
            waves.insert(0, left[1] if left[1] is not None else torch.zeros(1, 2, samples(len(left[0]))))
        if right:
            sound[..., -len(fade):] *= fade.flip(0)
            parts.append(right[0])
            waves.append(right[1] if right[1] is not None else torch.zeros(1, 2, samples(len(right[0]))))
        result = torch.cat(parts)
        joined = torch.cat(waves, -1)
        # Rounding the individual lengths can differ by one sample at a seam.
        return result, audio_track(F.pad(joined, (0, samples(len(result)) - joined.shape[-1])))


class H3Guides:
    """Use the native AV guide at each available boundary, including end-only retakes."""

    CATEGORY = "Studio/Video"
    FUNCTION = "apply"
    RETURN_TYPES = ("CONDITIONING",)

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "positive": ("CONDITIONING",), "latent": ("LATENT",),
            "vae": ("VAE",), "audio_vae": ("VAE",), "resume_frame": ("INT",),
        }, "optional": {
            "before": ("IMAGE",), "before_audio": ("AUDIO",),
            "after": ("IMAGE",), "after_audio": ("AUDIO",),
        }}

    def apply(self, positive, latent, vae, audio_vae, resume_frame, before=None,
              before_audio=None, after=None, after_audio=None):
        from comfy_extras.nodes_minimax_h3 import MiniMaxH3AddGuide

        for idx, images, audio in ((0, before, before_audio), (resume_frame, after, after_audio)):
            if images is not None:
                positive, = MiniMaxH3AddGuide.execute(
                    positive, latent, idx, vae=vae, audio_vae=audio_vae, image=images, audio=audio,
                ).result
        return (positive,)
