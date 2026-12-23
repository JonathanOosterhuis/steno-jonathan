import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from src.speaker_echo import likely_mic_echo, remove_transcript_echoes


class SpeakerEchoTests(unittest.TestCase):
    def setUp(self):
        self.segments = [{"start": i, "end": i + 1} for i in range(0, 20, 2)]
        rng = np.random.default_rng(42)
        call = rng.normal(0, 3000, 3998)
        guest = rng.normal(0, 3000, 3998)
        self.echo = np.column_stack((np.roll(call, 320) * 0.15, call)).astype("<i2").tobytes()
        self.guest = np.column_stack((guest, call)).astype("<i2").tobytes()

    @patch("src.transcriber._resolve_ffmpeg", return_value="ffmpeg")
    @patch("src.speaker_echo.subprocess.run")
    def test_quiet_delayed_echo_and_simultaneous_local_guest(self, run, resolve):
        run.return_value.stdout = self.echo
        shifted = [dict(start=s["start"] + 30, end=s["end"] + 30) for s in self.segments]
        self.assertTrue(likely_mic_echo("test", shifted, shifted, offset=30))
        self.assertIn("0.0", run.call_args_list[0].args[0])
        run.return_value.stdout = self.guest
        self.assertFalse(likely_mic_echo("test", self.segments, self.segments))
        run.return_value.stdout = bytes(len(self.echo))
        self.assertFalse(likely_mic_echo("test", self.segments, self.segments))
        run.side_effect = OSError()
        self.assertFalse(likely_mic_echo("test", self.segments, self.segments))

    @patch("src.speaker_echo.subprocess.run")
    def test_no_recording_or_insufficient_overlap(self, run):
        self.assertFalse(likely_mic_echo(None, self.segments, self.segments))
        self.assertFalse(likely_mic_echo("test", self.segments, []))
        self.assertFalse(likely_mic_echo("test", self.segments, self.segments[:6] * 2))
        run.assert_not_called()


class TranscriptEchoTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.mic = Path(directory.name) / "local.wav"
        self.call = Path(directory.name) / "remote.wav"
        rng = np.random.default_rng(42)
        call = rng.normal(0, 3000, 16000 * 6)
        local = np.roll(call, 1600) * 0.3
        local[32000:] = rng.normal(0, 1500, len(local) - 32000)
        for path, samples in [(self.mic, local), (self.call, call)]:
            with wave.open(str(path), "wb") as channel:
                channel.setparams((1, 2, 16000, 0, "NONE", ""))
                channel.writeframes(samples.astype("<i2").tobytes())
        self.echo = dict(start=0.4, end=0.9, text="Okay.")
        self.local = dict(start=2.2, end=2.7, text="Okay.")

    def test_require_both_channels_and_preserve_local_speech(self):
        for segment, remote in [
            (self.local, [self.local]),
            (self.echo, []),
            (self.echo, [self.local]),
            (self.echo, [dict(self.echo, text="No!")]),
            (dict(self.echo, has_timestamps=False), [self.echo]),
            (dict(self.echo, end=3.0), [dict(self.echo, end=3.0)]),
        ]:
            with self.subTest(segment=segment, remote=remote):
                self.assertEqual(remove_transcript_echoes(
                    [segment], remote, self.mic, self.call), [segment])

    def test_split_text_and_unreadable_audio(self):
        segment = dict(start=0.4, end=1.6, text="We need a new quote")
        refs = [dict(start=0.3, end=0.9, text="We need"),
                dict(start=0.9, end=1.5, text="a new coat")]
        self.assertEqual(remove_transcript_echoes([segment], refs, self.mic, self.call), [])
        self.call.unlink()
        self.assertEqual(remove_transcript_echoes([segment], refs, self.mic, self.call), [segment])

    @patch("src.transcriber._run_steno_diarize", return_value=None)
    @patch("src.transcriber._identity_matching_enabled", return_value=False)
    def test_final_text_labels_and_manifest_agree(self, identity, diarize):
        from src.transcriber import WhisperTranscriber

        engine = WhisperTranscriber.__new__(WhisperTranscriber)
        engine.backend = "parakeet"
        engine._split_stereo_to_channels = Mock(return_value=(self.mic, self.call, 6.0))
        engine._check_rms_energy = Mock(return_value=True)
        engine.transcribe_audio = Mock(side_effect=[
            {"text": "Okay. Okay.", "segments": [self.echo, self.local]},
            {"text": "Okay.", "segments": [dict(self.echo)]},
        ])
        result = engine.transcribe_diarised(self.mic.parent / "source.webm")
        self.assertEqual(result["text"], "Okay.\n\nOkay.")
        self.assertEqual(result["diarised_text"], "[00:00] [Others] Okay.\n\n[00:02] [You] Okay.")
        self.assertEqual([x["channel"] for x in result["turn_manifest"]], ["system", "mic"])

    def test_only_duplicate_part_of_a_split_sentence_is_dropped(self):
        from src.speaker_echo import remove_turn_echoes

        call = (0.32, "Guest", "Okay. Let's begin.", "system", "s1", True)
        echo = (0.4, "Speaker 5", "Okay.", "mic", "m2", True)
        different = (0.4, "You", "Okay, wait.", "mic", "m1", True)
        reply = (2.25, "You", "Let's begin.", "mic", "m1", True)
        untimed = (0.4, "You", "Okay.", "mic", None, False)
        self.assertEqual(remove_turn_echoes(
            [call, echo, different, reply, untimed], self.mic, self.call),
            [call, different, reply, untimed])
