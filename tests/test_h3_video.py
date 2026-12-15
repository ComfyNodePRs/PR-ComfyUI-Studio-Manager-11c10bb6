"""Exercise H3 clip timing and splice behavior without model files or a job queue."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import torch
from studio_manager.video import h3_video as video


def clip(length, value=1, audio=True):
    frames = torch.full((length, 2, 2, 3), float(value))
    sound = torch.full((1, 2, video.samples(length)), float(value)) if audio else None
    return frames, sound


class TimelineTests(unittest.TestCase):
    def test_convert_and_trim(self):
        images = torch.arange(30).view(30, 1, 1, 1).float().expand(-1, 2, 2, 3)
        data = SimpleNamespace(images=images, frame_rate=30, audio=None)
        source = SimpleNamespace(get_duration=lambda: 1,
                                 as_trimmed=lambda *a, **kw: SimpleNamespace(get_components=lambda: data))
        frames, sound = video.read_clip(source, (2, 2))
        self.assertEqual(len(frames), 24)
        self.assertEqual(frames[12, 0, 0, 0], 15)
        self.assertIsNone(sound)

    def test_edit_removes_padding_and_preserves_audio(self):
        frames, sound = clip(121)
        with patch.object(video, "read_clip", return_value=(frames, sound)):
            padded, _, _, _, n, cut = video.H3Clip().prepare(None, 6)
        self.assertEqual(n, 124)
        result, audio = video.H3Finish().assemble(padded, cut)
        self.assertTrue(torch.equal(frames, result))
        self.assertTrue(torch.equal(audio["waveform"], sound))

    def splice(self, mode, length, start=0):
        with patch.object(video, "read_clip", side_effect=[clip(96), clip(30, 2, False)]):
            a, _, b, _, _, _, count, resume, cut = video.H3Transition().prepare(
                "first", mode, length / 24, "second", start / 24)
        self.assertEqual(count % 17, 5)
        self.assertEqual(resume, (len(a) if a is not None else 0) + length)
        if b is not None:
            self.assertLessEqual(resume + len(b), count)
        generated, sound = clip(count, 3)
        frames, audio = video.H3Finish().assemble(generated, cut, video.audio_track(sound))
        self.assertEqual(audio["waveform"].shape[-1], video.samples(len(frames)))
        return frames[:, 0, 0, 0].tolist(), audio["waveform"]

    def test_extend_and_bridge_avoid_duplicate_context(self):
        frames, _ = self.splice("extend", 49)
        self.assertEqual(frames, [1] * 96 + [3] * 49)
        frames, wave = self.splice("bridge", 48)
        self.assertEqual(frames, [1] * 96 + [3] * 48 + [2] * 30)
        self.assertTrue((wave[..., video.samples(144):] == 0).all())

    def test_retake_supports_edges_and_preserves_surroundings(self):
        for start in (0, 1, 25, 71, 72):
            frames, wave = self.splice("retake", 24, start)
            self.assertEqual(frames, [1] * start + [3] * 24 + [1] * (72 - start))
            self.assertTrue((wave[..., :video.samples(start)] == 1).all())
        for start in (73, 96):
            with self.assertRaises(ValueError):
                self.splice("retake", 24, start)
        with self.assertRaises(ValueError):
            self.splice("retake", 96)

    def test_edit_size_and_frame_rate_round_trip(self):
        source = SimpleNamespace(get_dimensions=lambda: (160, 90), get_frame_rate=lambda: 30,
                                 get_duration=lambda: 1)
        data = SimpleNamespace(images=torch.ones(30, 90, 160, 3), frame_rate=30, audio=None)
        source.as_trimmed = lambda *a, **kw: SimpleNamespace(get_components=lambda: data)
        self.assertEqual(video.edit_format(source, "maximum"), ((468, 832), 30))
        padded, _, w, h, _, cut = video.H3Clip().prepare(source, 14, "original")
        self.assertEqual((w, h), (160, 96))
        frames, audio, fps = video.H3Finish().export(padded, cut)
        self.assertEqual(frames.shape, (30, 90, 160, 3))
        self.assertEqual(fps, 30)
        self.assertIsNone(audio)

    def test_large_portrait_and_short_side_limit(self):
        source = SimpleNamespace(get_dimensions=lambda: (1080, 1920), get_frame_rate=lambda: 25)
        self.assertEqual(video.edit_format(source, "original"), ((832, 468), 25))
        source.get_dimensions = lambda: (800, 800)
        self.assertEqual(video.edit_format(source, "maximum"), ((480, 480), 25))

    def test_custom_dimensions_for_edits_and_extensions(self):
        source = SimpleNamespace(get_dimensions=lambda: (1920, 1080), get_frame_rate=lambda: 30)
        self.assertEqual(video.edit_format(source, "custom", 640, 360), ((360, 640), 30))
        for width, height in [(640, 400), (641, 360), (1920, 1080), (0, 0)]:
            with self.assertRaises(ValueError):
                video.edit_format(source, "custom", width, height)
        with patch.object(video, "read_clip", return_value=clip(96)):
            for node in (video.H3Clip(), video.H3Transition()):
                kwargs = {"mode": "extend"} if isinstance(node, video.H3Transition) else {}
                result = node.prepare(source, duration=2, edit_size="custom", width=640, height=360, **kwargs)
                self.assertEqual(result[-1].size, (360, 640))
