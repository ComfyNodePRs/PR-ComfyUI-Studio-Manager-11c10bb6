"""ComfyUI schemas and input validation. Inference libraries stay out of startup."""

from typing import ClassVar

from . import runtime
from .layout import ENGINES, resolve_package

SPEAKERS = [
    "Aiden",
    "Dylan",
    "Eric",
    "Ono_Anna",
    "Ryan",
    "Serena",
    "Sohee",
    "Uncle_Fu",
    "Vivian",
]
TEXT = ("STRING", {"default": "", "multiline": True})


class Speech:
    CATEGORY = "Studio/Speech"
    RETURN_TYPES = ("AUDIO",)
    FUNCTION = "speak"
    operation = "tts"
    requires_transcript = False
    fields: ClassVar[dict] = {}

    @classmethod
    def INPUT_TYPES(cls):
        inputs = {
            "model": (cls.models,),
            "text": TEXT,
            "seed": ("INT", {"default": 42, "min": 0, "max": 4294967295}),
            **cls.fields,
        }
        if cls.operation == "clone":
            inputs.update(reference_audio=("AUDIO",), reference_text=TEXT)
        return {"required": inputs}

    def speak(
        self,
        model,
        text,
        seed,
        *,
        reference_audio=None,
        reference_text="",
        voice_description="",
        speaker="",
    ):
        import folder_paths

        if model not in self.models:
            raise ValueError("Choose a model for this voice.")
        if not text.strip():
            raise ValueError("Enter some text to read aloud.")
        if self.operation == "design" and not voice_description.strip():
            raise ValueError("Describe how the voice should sound.")
        if self.operation == "clone" and reference_audio is None:
            raise ValueError("Add a reference recording.")
        if self.requires_transcript and not reference_text.strip():
            raise ValueError("Enter the exact transcript of the reference recording.")

        directory, ready = resolve_package(folder_paths, model)
        if not ready:
            raise FileNotFoundError(
                f"Add the missing files for {directory.name} in Model management."
            )

        return (
            runtime.synthesize(
                self.engine,
                self.operation,
                directory,
                text=text.strip(),
                seed=seed,
                reference_audio=reference_audio,
                reference_text=reference_text.strip(),
                description=voice_description.strip(),
                speaker=speaker,
            ),
        )


def qwen_models(variant):
    return sorted(
        (m for m in ENGINES["qwen"]["models"] if m.endswith(variant)), reverse=True
    )


class QwenTTS(Speech):
    engine = "qwen"
    models = qwen_models("-CustomVoice")
    fields: ClassVar[dict] = {
        "speaker": (SPEAKERS, {"default": "Vivian"}),
        "voice_description": TEXT,
    }

    def speak(self, model, text, seed, *, speaker, voice_description=""):
        if speaker not in SPEAKERS:
            raise ValueError("Choose a preset voice.")
        return super().speak(
            model, text, seed, speaker=speaker, voice_description=voice_description
        )


class QwenClone(Speech):
    engine = "qwen"
    operation = "clone"
    models = qwen_models("-Base")


class QwenDesign(Speech):
    fields: ClassVar[dict] = {"voice_description": TEXT}
    engine = "qwen"
    operation = "design"
    models = qwen_models("-VoiceDesign")


class VoxTTS(Speech):
    engine = "vox"
    models = ENGINES["vox"]["models"]


class VoxClone(VoxTTS):
    operation = "clone"


class VoxDesign(VoxTTS):
    fields: ClassVar[dict] = {"voice_description": TEXT}
    operation = "design"


class BreezeTTS(Speech):
    engine = "breeze"
    models = ENGINES["breeze"]["models"]


class BreezeClone(BreezeTTS):
    operation = "clone"
    requires_transcript = True
    fields: ClassVar[dict] = {"voice_description": TEXT}


class BreezeDesign(BreezeTTS):
    operation = "design"
    fields: ClassVar[dict] = {"voice_description": TEXT}


NODE_CLASS_MAPPINGS = {
    "StudioQwenTTS": QwenTTS,
    "StudioQwenClone": QwenClone,
    "StudioQwenDesign": QwenDesign,
    "StudioVoxTTS": VoxTTS,
    "StudioVoxClone": VoxClone,
    "StudioVoxDesign": VoxDesign,
    "StudioBreezeTTS": BreezeTTS,
    "StudioBreezeClone": BreezeClone,
    "StudioBreezeDesign": BreezeDesign,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "StudioQwenTTS": "Qwen3-TTS · Read Aloud",
    "StudioQwenClone": "Qwen3-TTS · Clone Voice",
    "StudioQwenDesign": "Qwen3-TTS · Design Voice",
    "StudioVoxTTS": "VoxCPM2 · Read Aloud",
    "StudioVoxClone": "VoxCPM2 · Clone Voice",
    "StudioVoxDesign": "VoxCPM2 · Design Voice",
    "StudioBreezeTTS": "Breeze TTS 2 · Read Aloud",
    "StudioBreezeClone": "Breeze TTS 2 · Clone Voice",
    "StudioBreezeDesign": "Breeze TTS 2 · Design Voice",
}
