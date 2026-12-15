"""Node and runtime checks using temporary recordings and model doubles."""

import json
import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import soundfile as sf
import torch
from studio_manager.speech import audio, breeze, nodes, qwen, runtime, vox
from studio_manager.speech.breeze_infer import templates
from studio_manager.speech.layout import PACKAGES


class SpeechTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        paths = SimpleNamespace(
            models_dir=self.root / "models",
            folder_names_and_paths={},
        )
        self.management = Mock()
        self.management.get_torch_device.return_value = torch.device("cpu")
        self.enterContext(
            patch.dict(
                sys.modules,
                {
                    "folder_paths": paths,
                    "comfy": SimpleNamespace(model_management=self.management),
                },
            )
        )
        self.enterContext(
            patch.object(runtime, "interpreter", return_value=Path(sys.executable))
        )
        self.audio = {
            "waveform": torch.tensor([[[0.5, 0.8], [0.25, 0.2]]]),
            "sample_rate": 24000,
        }

    def package(self, key):
        directory = self.root / "models/TTS" / key
        for group in PACKAGES[key]["required_files"]:
            path = directory / group[0]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")
        return directory

    def test_qwen_small_models_route_to_their_own_packages(self):
        prefix = "qwen3_tts/Qwen3-TTS-12Hz-"
        for node, variant, operation, options in (
            (nodes.QwenTTS, "CustomVoice", "tts", {"speaker": "Vivian"}),
            (nodes.QwenClone, "Base", "clone", {"reference_audio": self.audio}),
        ):
            with self.subTest(variant=variant):
                key = f"{prefix}0.6B-{variant}"
                models = node.INPUT_TYPES()["required"]["model"][0]
                self.assertEqual(models, [f"{prefix}1.7B-{variant}", key])
                directory = self.package(key)
                with patch.object(runtime, "synthesize") as synthesize:
                    node().speak(key, "Test", 42, **options)
                self.assertEqual(
                    synthesize.call_args.args, ("qwen", operation, directory)
                )
                self.assertEqual(synthesize.call_args.kwargs["description"], "")
        self.assertEqual(nodes.QwenDesign.models, [prefix + "1.7B-VoiceDesign"])

    def test_breeze_uses_one_package_and_requires_a_transcript_for_cloning(self):
        key = "Breeze-TTS-2"
        directory = self.package(key)
        index = directory / "model.safetensors.index.json"
        with self.assertRaisesRegex(FileNotFoundError, "missing files"):
            nodes.BreezeTTS().speak(key, "Hello", 42)
        weights = {
            "a": "model-00001-of-00002.safetensors",
            "b": "model-00002-of-00002.safetensors",
        }
        index.write_text(json.dumps({"weight_map": weights}))
        clone = {"reference_audio": self.audio, "reference_text": "   "}
        with self.assertRaisesRegex(ValueError, "exact transcript"):
            nodes.BreezeClone().speak(key, "Hello", 42, **clone)
        with self.assertRaisesRegex(ValueError, "Describe"):
            nodes.BreezeDesign().speak(key, "Hello", 42)
        self.management.get_torch_device.assert_not_called()

        clone["reference_text"] = " Original "
        for node, operation, options in (
            (nodes.BreezeTTS, "tts", {}),
            (nodes.BreezeDesign, "design", {"voice_description": "Warm"}),
            (nodes.BreezeClone, "clone", clone),
            (nodes.BreezeClone, "clone", {**clone, "voice_description": "Slow"}),
        ):
            with self.subTest(node=node), patch.object(runtime, "synthesize") as run:
                node().speak(key, "Hello", 42, **options)
                self.assertEqual(run.call_args.args, ("breeze", operation, directory))
                self.assertEqual(
                    run.call_args.kwargs["description"],
                    options.get("voice_description", ""),
                )
                self.assertEqual(
                    run.call_args.kwargs["reference_text"],
                    options.get("reference_text", "").strip(),
                )

    def test_missing_model_and_invalid_inputs_fail_before_inference(self):
        model = nodes.QwenClone.models[0]
        with self.assertRaises(ValueError):
            nodes.QwenClone().speak(model, "Hello", 2)
        with self.assertRaisesRegex(FileNotFoundError, "missing files"):
            nodes.QwenClone().speak(model, "Hello", 2, reference_audio=self.audio)
        with self.assertRaises(ValueError):
            nodes.QwenDesign().speak(nodes.QwenDesign.models[0], "Hello", 2)
        with self.assertRaises(ValueError):
            nodes.VoxTTS().speak("../outside", "Hello", 2)
        self.management.get_torch_device.assert_not_called()

    def test_missing_plugin_dependencies_report_a_repair_without_installing(self):
        key = "VoxCPM2"
        self.package(key)
        with (
            patch.object(runtime, "interpreter", return_value=self.root / "missing"),
            patch.object(runtime, "_run") as run,
        ):
            with self.assertRaisesRegex(RuntimeError, "Reinstall Studio Manager"):
                nodes.VoxTTS().speak(key, "Hello", 2)
            run.assert_not_called()

    def test_cloning_converts_stereo_to_mono_and_removes_private_files(self):
        def run(command, work, interrupt):
            self.work = work
            request = json.loads((work / "request.json").read_text())
            self.assertEqual(request["operation"], "clone")
            self.assertEqual(request["seed"], 4294967295)
            self.assertEqual(request["reference_text"], "Original line")
            samples, rate = sf.read(work / "reference.wav")
            self.assertEqual(rate, 24000)
            self.assertEqual(samples.tolist(), [0.375, 0.5])
            sf.write(work / "speech.wav", samples, 48000)

        key = "VoxCPM2"
        self.package(key)
        with (
            patch.object(runtime, "_run", run),
        ):
            (result,) = nodes.VoxClone().speak(
                key,
                "Hello",
                4294967295,
                reference_audio=self.audio,
                reference_text=" Original line ",
            )
        self.assertEqual(result["sample_rate"], 48000)
        self.assertEqual(tuple(result["waveform"].shape), (1, 1, 2))
        self.assertFalse(self.work.exists())

    def test_silent_or_invalid_results_are_not_returned(self):
        path = self.root / "out.wav"
        for samples in ([0.0, 0.0], [0.5, float("nan")]):
            sf.write(path, samples, 16000, subtype="FLOAT")
            with self.assertRaises(RuntimeError):
                audio.read_output(path)

    def test_interrupt_kills_and_reaps_the_worker(self):
        process = Mock()
        process.poll.return_value = None
        with patch.object(runtime.subprocess, "Popen") as popen:
            popen.return_value.__enter__.return_value = process
            with self.assertRaises(InterruptedError):
                runtime._run(
                    ["inference"], self.root, Mock(side_effect=InterruptedError)
                )
        process.kill.assert_called_once()
        process.wait.assert_called_once()

    def test_worker_with_local_model_double(self):
        key = nodes.QwenTTS.models[0]
        self.package(key)
        (self.root / "qwen_tts.py").write_text(
            "class Qwen3TTSModel:\n"
            "    @classmethod\n"
            "    def from_pretrained(cls, path, **kwargs):\n"
            '        assert kwargs["local_files_only"]\n'
            "        return cls()\n"
            "    def generate_custom_voice(self, *, text, speaker, instruct, language):\n"
            '        assert speaker == "Vivian" and instruct == "Quiet"\n'
            "        return [[0.125, 0.25]], 24000\n"
        )
        with (
            patch.dict(os.environ, {"PYTHONPATH": str(self.root)}),
        ):
            (result,) = nodes.QwenTTS().speak(
                key, "Test", 42, speaker="Vivian", voice_description="Quiet"
            )
        self.assertEqual(result["waveform"].tolist(), [[[0.125, 0.25]]])


class AdapterTests(unittest.TestCase):
    def test_breeze_selects_templates_and_guidance_for_each_voice_mode(self):
        loader, model, codec = Mock(), Mock(), Mock()
        loader.load_runtime.return_value = Mock(), model, codec
        model.generate.return_value = [[0.25]]
        codec.get_output_sample_rate.return_value = 24000
        modules = {"breeze_infer.runtime": loader, "breeze_infer.templates": templates}
        recording = Path("sample.wav")
        for template, reference, description, scale in (
            ("tts_plain", None, "", 1.0),
            ("tts_instruction", None, "Warm", 4.0),
            ("ref_clone_tata", recording, "", 1.0),
            ("ref_edit_tata", recording, "Quiet", 4.0),
        ):
            with (
                self.subTest(template=template),
                patch.dict(sys.modules, modules),
                patch.object(templates, "prepare_inputs", return_value={}) as prepare,
            ):
                samples, rate = breeze.synthesize(
                    Path("model"),
                    text="Hello",
                    device="cpu",
                    seed=42,
                    description=description,
                    reference=reference,
                    reference_text="Original" if reference else "",
                )
                requests, selected = prepare.call_args.args[-2:]
                self.assertEqual(selected.name, template)
                self.assertEqual(requests[0].get("instruction", ""), description)
                self.assertEqual(prepare.call_args.kwargs["guidance_scale"], scale)
                loader.set_all_seeds.assert_called_with(42)
                self.assertIs(model.generate.call_args.kwargs["audio_tokenizer"], codec)
                self.assertTrue(model.generate.call_args.kwargs["output_audio"])
                self.assertEqual((samples, rate), ([0.25], 24000))

    def test_qwen_transcript_switches_clone_method_and_design_uses_instructions(self):
        model = Mock()
        loader = Mock()
        loader.from_pretrained.return_value = model
        model.generate_voice_clone.return_value = ([[0.5]], 24000)
        model.generate_voice_design.return_value = ([[0.5]], 24000)
        params = {
            "text": "Hello",
            "device": "cpu",
            "speaker": "",
            "description": "Warm",
            "reference": Path("sample.wav"),
        }
        with patch.dict(
            sys.modules, {"qwen_tts": SimpleNamespace(Qwen3TTSModel=loader)}
        ):
            for transcript in ["", "Original"]:
                qwen.synthesize(
                    Path("model"),
                    operation="clone",
                    reference_text=transcript,
                    **params,
                )
                args = model.generate_voice_clone.call_args.kwargs
                self.assertEqual(args["ref_audio"], "sample.wav")
                self.assertEqual(args["x_vector_only_mode"], not transcript)
                self.assertEqual(args["ref_text"], transcript or None)
            qwen.synthesize(
                Path("model"), operation="design", reference_text="", **params
            )
            self.assertEqual(
                model.generate_voice_design.call_args.kwargs["instruct"], "Warm"
            )

    def test_vox_prompt_audio_requires_transcript_and_design_prefixes_text(self):
        loader = Mock()
        model = loader.return_value
        model.tts_model.sample_rate = 48000
        with patch.dict(sys.modules, {"voxcpm": SimpleNamespace(VoxCPM=loader)}):
            for transcript in ["", "Original"]:
                vox.synthesize(
                    Path("model"),
                    text="Hello",
                    device="cpu",
                    description="",
                    reference=Path("sample.wav"),
                    reference_text=transcript,
                )
                args = model.generate.call_args.kwargs
                self.assertEqual(args["reference_wav_path"], "sample.wav")
                self.assertEqual("prompt_wav_path" in args, bool(transcript))
                self.assertEqual(args.get("prompt_text"), transcript or None)
            vox.synthesize(
                Path("model"),
                text="Hello",
                device="cpu",
                description="Soft",
                reference=None,
                reference_text="",
            )
            model.generate.assert_called_with(text="(Soft)Hello")
            self.assertFalse(loader.call_args.kwargs["enable_denoiser"])
