"""Verify reference edits using small tensors and in-memory ComfyUI doubles."""

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import torch
from studio_manager.video import NODE_CLASS_MAPPINGS
from studio_manager.video.h3_video import H3Finish, VideoCut, audio_track, samples


class Streams(tuple):
    def unbind(self):
        return self


class ReferenceEditTests(unittest.TestCase):
    def setUp(self):
        self.node = NODE_CLASS_MAPPINGS["StudioH3Remake"]()
        self.model = object()
        self.clip = Mock()
        self.clip.encode_from_tokens_scheduled.return_value = [[object(), {"tag": 42}]]
        self.video = Mock()
        self.video.encode.side_effect = lambda pixels: torch.ones(
            1, 24, 1 if len(pixels) == 1 else 37, 4, 6
        )
        self.audio = Mock()
        self.audio.encode.side_effect = lambda wave: torch.ones(
            1, 32, 2, wave.shape[1] // 800
        )
        self.frames = torch.zeros(124, 64, 96, 3)
        self.still = torch.ones(1, 32, 48, 4)

        def empty(width, height, length):
            self.assertEqual((width, height, length), (96, 64, 124))
            streams = Streams(
                (torch.zeros(1, 24, 37, 4, 6), torch.zeros(1, 32, 2, 207))
            )
            return SimpleNamespace(result=({"samples": streams},))

        def add_guide(positive, latent, frame, *, vae, image):
            anchor = {"resolved_frame_index": frame, "latent": vae.encode(image)}
            return SimpleNamespace(
                result=(values(positive, {"minimax_keyframes": [anchor]}),)
            )

        def values(positive, additions):
            return [[text, {**data, **additions}] for text, data in positive]

        self.timing = Mock(
            side_effect=lambda positive, additions, **kw: (
                values(positive, additions) + positive
            )
        )
        modules = {
            "comfy.nested_tensor": SimpleNamespace(NestedTensor=Streams),
            "comfy_extras.nodes_minimax_h3": SimpleNamespace(
                EmptyMiniMaxH3LatentAV=SimpleNamespace(execute=empty),
                MiniMaxH3AddGuide=SimpleNamespace(execute=add_guide),
                AUDIO_LATENT_FPS=40,
            ),
            "node_helpers": SimpleNamespace(
                conditioning_set_values=values,
                conditioning_set_values_with_timestep_range=self.timing,
            ),
        }
        self.enterContext(patch.dict(sys.modules, modules))

    def prepare(self, cut, time, mode="edit"):
        return getattr(self.node, self.node.FUNCTION)(
            model=self.model,
            clip=self.clip,
            vae=self.video,
            audio_vae=self.audio,
            source=self.frames,
            reference=self.still,
            cut=cut,
            mode=mode,
            prompt="Embroidered denim jacket",
            frame_time=time,
        )

    def test_references_survive_the_anchor_and_audio_is_preserved(self):
        sound = audio_track(torch.rand(1, 2, samples(120)))
        cut = VideoCut(0, 120, original_audio=sound)
        model, positive, latent = self.prepare(cut, 0.5, "swap")
        self.assertIs(model, self.model)
        early, late = (info for _, info in positive)
        self.assertEqual(early["tag"], 42)
        self.assertNotIn("minimax_keyframes", late)
        (anchor,) = early["minimax_keyframes"]
        self.assertEqual(anchor["resolved_frame_index"], 12)
        motion, picture = early["minimax_refs"]
        self.assertEqual((motion["kind"], picture["kind"]), ("video", "image"))
        self.assertEqual(motion["latent_t"], 37)
        self.assertIs(picture["latent"], anchor["latent"])
        self.assertIs(late["minimax_refs"], early["minimax_refs"])
        self.assertEqual(self.video.encode.call_count, 2)
        self.assertEqual(
            self.video.encode.call_args_list[0].args[0].shape, (1, 64, 96, 3)
        )
        # The six-step workflow anchors its first four evaluations.
        end = self.timing.call_args.kwargs["end_percent"]
        self.assertAlmostEqual(12 * (1 - end) / (12 - 11 * end), 0.9)
        wave = self.audio.encode.call_args.args[0]
        self.assertEqual(wave.shape, (1, 207 * 800, 2))
        self.assertTrue(
            torch.equal(wave[:, : samples(120)], sound["waveform"].movedim(1, -1))
        )
        self.assertFalse(wave[:, samples(120) :].any())
        video, audio = latent["samples"].unbind()
        self.assertFalse(video.any())
        self.assertTrue(audio.all())
        video_mask, audio_mask = latent["noise_mask"].unbind()
        self.assertTrue(video_mask.all())
        self.assertFalse(audio_mask.any())
        output, track, _ = H3Finish().export(self.frames, cut)
        self.assertEqual(len(output), 120)
        self.assertIs(track, sound)

    def test_prompt_uses_the_real_timeline_for_both_edit_modes(self):
        texts = []
        for mode in ("swap", "edit"):
            _, _, latent = self.prepare(VideoCut(0, 121), 1.5, mode)
            self.assertFalse(latent["samples"].unbind()[1].any())
            text = self.clip.tokenize.call_args.args[0]
            self.assertEqual(
                [line.split(":")[0] for line in text.splitlines() if line],
                [
                    "subject_definitions",
                    "summary",
                    "retention_analysis",
                    "detailed_description",
                    "overall_soundscape",
                    "non_diegetic_music",
                ],
            )
            for tag in (
                "<Video 1>",
                "<Picture 1>",
                "<Subject 1>",
                "Embroidered denim jacket",
                "00:01.500",
                "00:05.000",
            ):
                self.assertIn(tag, text)
            texts.append(text)
        self.assertNotEqual(*texts)
        self.audio.encode.assert_not_called()

    def test_out_of_range_times_and_empty_images_fail_before_encoding(self):
        cut = VideoCut(0, 120)
        for time in (-0.01, 119.75 / 24, 5, float("nan")):
            with self.subTest(time=time), self.assertRaises(ValueError):
                self.prepare(cut, time)
        self.still = self.still[:0]
        with self.assertRaises(ValueError):
            self.prepare(cut, 0)
        self.clip.tokenize.assert_not_called()
        self.video.encode.assert_not_called()
