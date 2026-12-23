import shutil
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
        run.return_value.stdout = np.frombuffer(self.echo, dtype="<i2").reshape(-1, 2)[:, ::-1].tobytes()
        self.assertFalse(likely_mic_echo("test", self.segments, self.segments))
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
            (self.echo, [self.local]),
            (self.echo, [dict(self.echo, text="No!")]),
            (dict(self.echo, end=3.0), [dict(self.echo, end=3.0)]),
        ]:
            with self.subTest(segment=segment, remote=remote):
                self.assertEqual(remove_transcript_echoes(
                    [segment], remote, self.mic, self.call), ([segment], remote))

    def test_split_text_and_unreadable_audio(self):
        segment = dict(start=0.4, end=1.6, text="We need a new quote")
        refs = [dict(start=0.3, end=0.9, text="We need"),
                dict(start=0.9, end=1.5, text="a new coat")]
        self.assertEqual(remove_transcript_echoes([segment], refs, self.mic, self.call), ([], refs))
        self.call.unlink()
        self.assertIsNone(remove_transcript_echoes([segment], refs, self.mic, self.call))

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
            [call, echo, different, reply, untimed], self.mic, self.call,
            {(0.4, "m2", "Okay."): [(0.4, 0.9)],
             (0.4, "m1", "Okay, wait."): [(0.4, 0.9)],
             (2.25, "m1", "Let's begin."): [(2.25, 2.7)]}, {}),
            [call, different, reply, untimed])

    def test_reverse_echo_leaves_mic_original(self):
        original = dict(self.echo, start=0.3, end=0.8)
        self.assertEqual(remove_transcript_echoes(
            [original], [self.echo], self.call, self.mic), ([original], []))

    def test_ambiguous_direction_and_missing_timestamps(self):
        shutil.copyfile(self.mic, self.call)
        self.assertEqual(remove_transcript_echoes(
            [self.echo], [self.echo], self.mic, self.call), ([self.echo], [self.echo]))
        untimed = dict(self.echo, has_timestamps=False)
        self.assertEqual(remove_transcript_echoes(
            [untimed], [self.echo], self.mic, self.call), ([untimed], [self.echo]))

    def test_partial_echo_and_unknown_bounds_are_kept(self):
        from src.speaker_echo import remove_turn_echoes

        text = "I can send that to you today."
        turns = [(0.3, "Guest", text, "system", "s1", True),
                 (0.4, "You", text, "mic", "m1", True)]
        for ranges in [[], [(0.4, 4.5)], [(0.4, 1.1), (2.2, 4.5)]]:
            with self.subTest(ranges=ranges):
                self.assertEqual(remove_turn_echoes(
                    turns, self.mic, self.call, {(0.4, "m1", text): ranges}, {}), turns)
        self.assertEqual(remove_turn_echoes(
            turns, self.call, self.mic, {(0.4, "m1", text): [(0.4, 1.1)]}, {}), turns)
        self.assertEqual(remove_turn_echoes(
            turns, self.call, self.mic, {}, {(0.3, "s1", text): [(0.3, 1.2)]}), [turns[1]])

    def test_assigned_words_keep_actual_times_even_outside_diarizer_bounds(self):
        from src.transcriber import _assign_asr_segments_to_diar_segments

        segments = [dict(start=0.3, end=0.9, speaker="a"),
                    dict(start=2.0, end=5.8, speaker="b")]
        asr = [dict(start=0.3, end=5.8, text="Okay. Ready.", tokens=[
            dict(start=0.3, end=1.1, text="Okay."),
            dict(start=2.5, end=5.8, text=" Ready."),
        ])]
        ranges = {}
        _assign_asr_segments_to_diar_segments(asr, segments, turn_ranges=ranges)
        self.assertEqual(ranges, {(0.3, "a", "Okay."): [(0.3, 1.1)],
                                  (2.0, "b", "Ready."): [(2.5, 5.8)]})

    @patch("src.transcriber._run_steno_diarize", return_value=None)
    @patch("src.transcriber._identity_matching_enabled", return_value=False)
    def test_no_diarization_does_not_erase_a_partial_echo_or_independent_repeat(self, identity, diarize):
        from src.transcriber import WhisperTranscriber

        engine = WhisperTranscriber.__new__(WhisperTranscriber)
        engine.backend = "parakeet"
        engine._split_stereo_to_channels = Mock(return_value=(self.mic, self.call, 6.0))
        engine._check_rms_energy = Mock(return_value=True)
        segment = dict(start=0.4, end=4.8, text="I can send that to you today.")
        engine.transcribe_audio = Mock(return_value={"text": segment["text"], "segments": [segment]})
        result = engine.transcribe_diarised(self.mic.parent / "source.webm")
        self.assertEqual([x["channel"] for x in result["turn_manifest"]], ["mic", "system"])
        self.assertEqual(result["text"].count(segment["text"]), 2)

    @patch("src.transcriber._run_steno_diarize", return_value=None)
    @patch("src.transcriber._identity_matching_enabled", return_value=False)
    def test_reverse_echo_keeps_you_label_and_mic_provenance(self, identity, diarize):
        from src.transcriber import WhisperTranscriber

        engine = WhisperTranscriber.__new__(WhisperTranscriber)
        engine.backend = "parakeet"
        # Swap the fixture channels so the original is now the microphone.
        engine._split_stereo_to_channels = Mock(return_value=(self.call, self.mic, 6.0))
        engine._check_rms_energy = Mock(return_value=True)
        phrase = dict(start=0.3, end=1.5, text="I can send that today.")
        copy = dict(phrase, start=0.4, end=1.6)
        reply = dict(start=3.0, end=4.0, text="Thank you.")
        engine.transcribe_audio = Mock(side_effect=[
            {"text": phrase["text"], "segments": [phrase]},
            {"text": copy["text"] + " Thank you.", "segments": [copy, reply]},
        ])
        result = engine.transcribe_diarised(self.mic.parent / "source.webm")
        self.assertEqual(result["diarised_text"],
                         "[00:00] [You] I can send that today.\n\n[00:03] [Others] Thank you.")
        self.assertEqual([x["channel"] for x in result["turn_manifest"]], ["mic", "system"])

    def test_quiet_local_tail_is_not_silence(self):
        with wave.open(str(self.mic), "rb") as source:
            data = np.frombuffer(source.readframes(source.getnframes()), dtype="<i2").copy()
        data[32000:] //= 30
        with wave.open(str(self.mic), "wb") as target:
            target.setparams((1, 2, 16000, 0, "NONE", ""))
            target.writeframes(data.tobytes())
        turn = dict(start=0.4, end=4.8, text="Okay, yes.")
        self.assertEqual(remove_transcript_echoes(
            [turn], [turn], self.mic, self.call), ([turn], [turn]))

    def test_punctuation_delay_does_not_mask_real_words(self):
        from src.speaker_echo import speech_span

        segment = dict(start=0.4, end=4.8, text="Okay.", tokens=[
            dict(start=0.4, end=0.9, text="Okay"),
            dict(start=4.6, end=4.8, text="."),
        ])
        self.assertEqual(speech_span(segment), (0.4, 0.9))
        segment["text"] = "Okay, yes."
        self.assertEqual(speech_span(segment), (0.4, 4.8))
        segment["tokens"].insert(1, dict(start=3.0, end=4.2, text=" yes"))
        self.assertEqual(speech_span(segment), (0.4, 4.2))
        self.assertEqual(remove_transcript_echoes(
            [segment], [segment], self.mic, self.call), ([segment], [segment]))

    @patch("src.transcriber._run_steno_diarize", return_value=None)
    @patch("src.transcriber._identity_matching_enabled", return_value=False)
    def test_untimed_provider_uses_text_fallback_for_identical_channels(self, identity, diarize):
        from src.transcriber import WhisperTranscriber

        engine = WhisperTranscriber.__new__(WhisperTranscriber)
        engine.backend = "openai-asr"
        engine._split_stereo_to_channels = Mock(return_value=(self.mic, self.call, 6.0))
        engine._check_rms_energy = Mock(return_value=True)
        phrase = "This is the same whole-channel transcript."
        segment = dict(start=0.0, end=0.0, has_timestamps=False, text=phrase)
        engine.transcribe_audio = Mock(return_value={"text": phrase, "segments": [segment]})
        result = engine.transcribe_diarised(self.mic.parent / "source.webm")
        self.assertEqual(result["text"], phrase)
        self.assertEqual(result["turn_manifest"], [])
