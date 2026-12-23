import unittest
from unittest.mock import patch

import numpy as np

from src.speaker_echo import likely_mic_echo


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
